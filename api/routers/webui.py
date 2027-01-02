"""Endpoints behind the web UI's controls: status, model, settings, restart, plugins.

Each one is the counterpart of a CLI command. Conversations live in
``api.routers.chats``, memory, cache and statistics in their own routers.
"""
import asyncio
import logging
import os
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
from pydantic import BaseModel, Field

from _version import __version__ as VERSION
from api import app_config, login_cookie, runtime
from api.agent_reload import RestartFailed, SettingsRollbackFailed, apply_settings, restart_agents
from api.app_config import config
from api.dependencies import (
    ADMIN_READ,
    ADMIN_WRITE,
    AUTHENTICATED_WRITE,
    check_rate_limit,
    get_principal_id,
    rbac_manager,
    verify_api_key,
)
from api.errors import http_errors, require_available
from api.routers.plugins import _PLUGIN_QUEUE
from api.routers.system import _uptime, system_metrics
from api.security_config import _dev_bypass_allowed, env_true
from api.webui_settings import describe, validated
from api.worker_queue import run_serialized
from cli.ollama import context_limits, fetch_local_ollama_models, is_installed, ollama_catalog
from cli.plugin_commands import command_arguments
from cli.providers import PROVIDERS, SUGGESTED_OLLAMA_MODELS, configured_provider, ollama_base_url
from core.osint.compliance import OSINTCompliance
from core.plugins import get_plugin_manager
from core.plugins.lifecycle import load_enabled_plugins, shutdown_plugins
from core.rbac_manager import Role
from utils.config_file import ConfigConflict
from utils.patterns import strip_control_chars
from utils.validators import is_loopback_host, url_host

logger = logging.getLogger("crawllama")
router = APIRouter(prefix="/webui", tags=["webui"])

_MAX_PLUGIN_OUTPUT = 100_000


class SettingsUpdate(BaseModel):
    changes: dict[str, dict[str, Any]] = Field(..., min_length=1)
    restart: bool = True


class ModelSwitch(BaseModel):
    provider: str | None = None
    model: str = Field(..., min_length=1, max_length=200)


class PluginCommand(BaseModel):
    name: str = Field(..., min_length=1, max_length=100)
    arguments: str = Field("", max_length=2000)


def _role(request: Request, principal_id: str) -> Role:
    return Role.ADMIN if _dev_bypass_allowed(request) else rbac_manager.get_role(principal_id)


@router.get("/state", dependencies=[Depends(check_rate_limit)])
async def webui_state(request: Request, principal_id: str = Depends(get_principal_id)):
    """What the page needs to draw itself for this caller."""
    def collect() -> dict:
        role = _role(request, principal_id)
        try:
            commands = sorted(get_plugin_manager().get_all_commands())
        except Exception as exc:
            logger.error("Plugin commands unavailable (%s)", type(exc).__name__)
            commands = []
        return {
            "version": VERSION,
            "role": role.value,
            "can_write": role in (Role.USER, Role.ADMIN),
            "is_admin": role is Role.ADMIN,
            "remembered": login_cookie.remembered_key(request) is not None,
            "agent_ready": runtime.agent is not None,
            "provider": configured_provider(config),
            "model": str(config.get("llm", {}).get("model") or ""),
            "show_report": config.get("ui", {}).get("show_adaptive_report", True) is not False,
            "osint_accepted": OSINTCompliance(config=config).check_terms_accepted("default"),
            "plugin_commands": commands if role is Role.ADMIN else [],
        }

    with http_errors("Failed to read the state"):
        return await asyncio.to_thread(collect)


@router.post("/login", dependencies=AUTHENTICATED_WRITE)
async def stay_signed_in(request: Request, response: Response, api_key: str = Depends(verify_api_key)):
    """Keep this browser signed in for 30 days with an HttpOnly cookie."""
    if _dev_bypass_allowed(request):
        return {"remembered": False}  # there is no key to remember
    login_cookie.remember(request, response, api_key)
    return {"remembered": True}


@router.delete("/login", dependencies=AUTHENTICATED_WRITE)
async def sign_out(response: Response):
    """Forget the sign-in of this browser."""
    login_cookie.forget(response)
    return {"remembered": False}


@router.get("/system", dependencies=[Depends(check_rate_limit)])
async def system_load(request: Request):
    """Load of the computer. Unlike ``/stats`` this does not wait for an answer in progress."""
    with http_errors("Failed to read the system load"):
        return {"system": await asyncio.to_thread(system_metrics), "uptime": _uptime(request)}


# ---------- OSINT terms ----------

@router.get("/osint-terms", dependencies=[Depends(check_rate_limit)])
async def osint_terms():
    """The terms of use and whether this installation has accepted them."""
    def read() -> dict:
        compliance = OSINTCompliance(config=config)
        return {"accepted": compliance.check_terms_accepted("default"), "limits": compliance.rate_limits}

    with http_errors("Failed to read the OSINT terms"):
        return await asyncio.to_thread(read)


@router.post("/osint-terms/accept", dependencies=ADMIN_WRITE)
async def accept_osint_terms():
    """Accept the terms for this installation, as the CLI does at its first start."""
    with http_errors("Failed to save the acceptance"):
        await asyncio.to_thread(lambda: OSINTCompliance(config=config).accept_terms("default"))
        return {"accepted": True}


# ---------- model, settings, restart ----------

@router.get("/models", dependencies=ADMIN_READ)
async def list_models():
    """Current model, installed Ollama models and the known providers (``/model``)."""
    with http_errors("Failed to list models"):
        catalog, error = await asyncio.to_thread(ollama_catalog, config)
        # Embedding models cannot answer questions.
        answering = {name: info for name, info in catalog.items() if "embed" not in name.lower()}
        return {
            "provider": configured_provider(config),
            "model": str(config.get("llm", {}).get("model") or ""),
            "installed": list(answering),
            "details": answering,
            "gpu_memory_gb": _gpu_memory_gb(),
            "error": error,
            "providers": [{
                "name": provider.name,
                "description": provider.description,
                "default_model": provider.default_model,
                "suggestions": list(SUGGESTED_OLLAMA_MODELS) if provider.name == "ollama" else _hinted(provider),
                "api_key_env": provider.api_key_env if provider.needs_api_key else None,
                "ready": not provider.needs_api_key or bool(os.getenv(provider.api_key_env)),
            } for provider in PROVIDERS.values()],
        }


def _gpu_memory_gb() -> float | None:
    """Graphics memory available to Ollama; None if unknown or if Ollama runs on another computer."""
    metrics = runtime.system_monitor.get_latest_metrics() if runtime.system_monitor else None
    try:
        local = is_loopback_host(url_host(ollama_base_url(config.get("llm", {}))))
    except ValueError:
        local = False
    return (sum(metrics.gpu_memory_total) or None) if metrics and local else None


def _hinted(provider) -> list[str]:
    """Model names out of the CLI's one-line overview ("X Models: a (fast), b")."""
    names = [part.split("(")[0].strip() for part in provider.model_hint.partition(":")[2].split(", ")]
    return list(dict.fromkeys([provider.default_model, *(name for name in names if name and ")" not in name)]))


def _require_editable() -> None:
    if env_true("CRAWLLAMA_CONFIG_READ_ONLY"):
        raise HTTPException(
            status.HTTP_403_FORBIDDEN, "Configuration edits must be made on the host for this deployment"
        )
    if not app_config.CONFIG_LOADED_FROM_FILE:
        raise HTTPException(status.HTTP_409_CONFLICT, "config.json could not be loaded; refusing to overwrite it")


def _apply(changes: dict[str, dict[str, Any]], restart: bool) -> None:
    _require_editable()
    try:
        accepted = validated(changes, config)
        # A model client keeps its settings for life: a new model needs a new one.
        apply_settings(accepted, restart=restart or "llm" in accepted)
    except ConfigConflict as exc:
        raise HTTPException(
            status.HTTP_409_CONFLICT, "config.json was changed on disk. Restart the agent to load it, then try again."
        ) from exc
    except RestartFailed as exc:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            "The agent could not start with these settings. The previous ones were restored.",
        ) from exc
    except SettingsRollbackFailed as exc:
        raise HTTPException(
            status.HTTP_500_INTERNAL_SERVER_ERROR,
            "The previous agent is still running. Check config.json on the host before restarting.",
        ) from exc
    except ValueError as exc:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, str(exc)) from exc


@router.post("/model", dependencies=ADMIN_WRITE)
async def switch_model(request: ModelSwitch):
    """Switch the model, save it and restart the agent (``/model <name>``)."""
    def switch() -> dict:
        _require_editable()
        current_provider = configured_provider(config)
        provider = request.provider or current_provider
        model = request.model.strip()
        if provider == "ollama":
            installed, error = fetch_local_ollama_models(config)
            if error:
                raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, error)
            if not is_installed(model, installed):
                raise HTTPException(status.HTTP_400_BAD_REQUEST, "This model is not installed")
        changes: dict[str, Any] = {"model": model}
        if provider != current_provider:
            changes["provider"] = provider
        _apply({"llm": changes}, restart=True)
        # Lets the page warn about a model that cannot read much at once.
        limit = context_limits(config, [model]).get(model) if provider == "ollama" else None
        return {"provider": provider, "model": model, "context_limit": limit}

    with http_errors("Failed to switch the model"):
        return await runtime.run_agent_operation(switch)


@router.post("/model/unload", dependencies=ADMIN_WRITE)
async def unload_model():
    """Free the RAM/VRAM used by the Ollama model (``crawllama --stop``)."""
    def unload_current() -> None:
        agent = require_available(runtime.agent, "Agent not available")
        unload = getattr(agent.llm, "unload", None)
        if configured_provider(config) != "ollama" or not callable(unload):
            raise HTTPException(status.HTTP_400_BAD_REQUEST, "Only Ollama models can be unloaded")
        if not unload():
            raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, "Ollama did not unload the model")

    with http_errors("Failed to unload the model"):
        await runtime.run_agent_operation(unload_current)
        return {"status": "success"}


@router.get("/settings", dependencies=ADMIN_READ)
async def get_settings():
    """The settings form with the current values (``/settings``)."""
    with http_errors("Failed to read the settings"):
        return {
            "sections": describe(config),
            "editable": app_config.CONFIG_LOADED_FROM_FILE and not env_true("CRAWLLAMA_CONFIG_READ_ONLY"),
        }


@router.put("/settings", dependencies=ADMIN_WRITE)
async def put_settings(request: SettingsUpdate):
    """Save settings; with ``restart`` they take effect at once."""
    with http_errors("Failed to save the settings"):
        await runtime.run_agent_operation(_apply, request.changes, request.restart)
        return {"sections": describe(config), "editable": True}


def _restart_plugins() -> list[str]:
    shutdown_plugins(get_plugin_manager, logger)
    return load_enabled_plugins(get_plugin_manager, logger, lambda manager: manager.reload_config()) or []


@router.post("/restart", dependencies=ADMIN_WRITE)
async def restart():
    """Re-read config.json and restart agents and plugins (``/restart``)."""
    with http_errors("Failed to restart the agent"):
        try:
            await runtime.run_agent_operation(restart_agents)
        except RestartFailed as exc:
            raise HTTPException(
                status.HTTP_422_UNPROCESSABLE_CONTENT, "The restart failed. The previous agent keeps running."
            ) from exc
        return {"status": "success", "failed_plugins": await run_serialized(_PLUGIN_QUEUE, _restart_plugins)}


# ---------- plugins ----------

@router.post("/plugin-command", dependencies=ADMIN_WRITE)
async def plugin_command(request: PluginCommand):
    """Run a plugin's command (``/<name> arguments``) and return its output."""
    def run() -> str:
        command = get_plugin_manager().get_all_commands().get(request.name.lower())
        if command is None:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "Unknown plugin command")
        try:
            arguments = command_arguments(command, request.arguments)
        except TypeError as exc:
            raise HTTPException(status.HTTP_400_BAD_REQUEST, "Wrong arguments for this command") from exc
        except ValueError as exc:
            raise HTTPException(status.HTTP_400_BAD_REQUEST, "Unbalanced quotes in the arguments") from exc
        result = command(*arguments)
        return "" if result is None else strip_control_chars(str(result))[:_MAX_PLUGIN_OUTPUT]

    with http_errors("The plugin command failed"):
        return {"output": await run_serialized(_PLUGIN_QUEUE, run)}
