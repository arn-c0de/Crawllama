"""Ollama model discovery, tag comparison and explicit unload for the CLI."""
from collections.abc import Iterable
from contextlib import closing, nullcontext
from urllib.parse import urlsplit

from cli.errors import CrawllamaException
from cli.providers import configured_provider, ollama_base_url, valid_model_name
from cli.ui import console
from core.ollama_http import (
    OllamaSession,
    check_status,
    failure_message,
    json_object,
    unload_model,
)
from core.ollama_limits import context_limit
from utils.parallel_search import parallel_map
from utils.tor_mode import TorError, is_local_bypass_host, verified_tor_scope

# Timeouts (seconds) for requests to the local Ollama server
_OLLAMA_LIST_TIMEOUT = 3
_OLLAMA_STATUS_TIMEOUT = 5
_OLLAMA_UNLOAD_TIMEOUT = 30


def _ollama_get_json(base_url: str, path: str, timeout: float) -> dict:
    """Fetch one complete JSON object and always release its connection."""
    with OllamaSession() as session, closing(session.get(f"{base_url}{path}", timeout=timeout)) as response:
        check_status(response)
        return json_object(response)


def _ollama_model_names(payload: dict, *, include_aliases: bool = False) -> list[str]:
    """Collect names from the tags or running-models endpoint in server order."""
    if not isinstance(payload, dict):
        raise ValueError("Expected an Ollama model list")
    rows = payload.get("models")
    if payload.get("error") or not isinstance(rows, list):
        raise ValueError("Invalid Ollama model list")
    names: dict[str, None] = {}  # insertion-ordered set
    for row in rows:
        if not isinstance(row, dict):
            continue
        for key in ("name", "model"):
            value = row.get(key)
            if isinstance(value, str) and valid_model_name(value.strip()):
                names[value.strip()] = None
                if not include_aliases:
                    break
    if rows and not names:
        raise ValueError("Ollama returned no usable model names")
    return list(names)


def installed_models(llm_config: dict, timeout: float = _OLLAMA_STATUS_TIMEOUT) -> list[str]:
    """Read the catalog, propagating errors for callers with a retry policy."""
    payload = _ollama_get_json(ollama_base_url(llm_config), "/api/tags", timeout)
    return _ollama_model_names(payload)


def fetch_local_ollama_models(config: dict) -> tuple[list[str], str]:
    """Fetch locally downloaded Ollama models from Ollama API."""
    try:
        return installed_models(config.get("llm", {}), _OLLAMA_LIST_TIMEOUT), ""
    except Exception as e:
        return [], failure_message(e)


def ollama_catalog(config: dict) -> tuple[dict[str, dict], str]:
    """Installed models by name, each with its size in bytes and the capabilities Ollama reports."""
    try:
        payload = _ollama_get_json(ollama_base_url(config.get("llm", {})), "/api/tags", _OLLAMA_LIST_TIMEOUT)
        names = _ollama_model_names(payload)
    except Exception as e:
        return {}, failure_message(e)
    rows = {}
    for row in payload["models"]:
        for key in ("name", "model"):
            if isinstance(row, dict) and isinstance(row.get(key), str):
                rows.setdefault(row[key].strip(), row)
    catalog = {}
    for name in names:
        size, capabilities = rows[name].get("size"), rows[name].get("capabilities")
        catalog[name] = {
            "size": size if type(size) is int and size > 0 else None,
            # Left out by older Ollama versions
            "capabilities": [c for c in capabilities if isinstance(c, str)] if isinstance(capabilities, list) else [],
        }
    return catalog, ""


#: Below this, search results, pages and the conversation hardly fit into one request.
SMALL_CONTEXT_WINDOW = 8192


def context_limits(config: dict, models: list[str]) -> dict[str, int]:
    """Largest context window of each installed model; models Ollama does not describe are left out."""
    base_url = ollama_base_url(config.get("llm", {}))
    limits = parallel_map(lambda model: context_limit(base_url, model), models)
    return {model: limit for model, limit in zip(models, limits, strict=True) if limit}


def with_default_tag(model: str) -> str:
    """Ollama lists "llama3.1" as "llama3.1:latest"."""
    return model if ":" in model.rsplit("/", 1)[-1] else f"{model}:latest"


def is_installed(model: str, installed: Iterable[str]) -> bool:
    """Whether Ollama's list of *installed* models names *model*, with or without the default tag."""
    return with_default_tag(model) in {with_default_tag(name) for name in installed}


def stop_ollama_model(config: dict) -> None:
    """Unload the configured Ollama model from RAM/VRAM now (``--stop``).

    Ollama keeps a model loaded for ``keep_alive`` after the last request;
    this frees the memory right away. Ollama itself keeps running.
    Raises CrawllamaException when Ollama cannot be reached or refuses.
    """
    llm_config = config.get("llm", {})
    if configured_provider(config) != "ollama":
        console.print(
            f"[yellow]--stop only applies to Ollama; the provider is "
            f"'{llm_config.get('provider')}'. Nothing to unload.[/yellow]"
        )
        return

    model = llm_config.get("model")
    if not isinstance(model, str) or not valid_model_name(model.strip()):
        raise CrawllamaException("No model set in llm.model, nothing to unload", 1)

    model = model.strip()
    try:
        base_url = ollama_base_url(llm_config)
        hostname = urlsplit(base_url).hostname or ""
        routing = nullcontext() if is_local_bypass_host(hostname) else verified_tor_scope(config)
        with routing:
            _unload_running_model(base_url, model)
    except TorError as e:
        raise CrawllamaException(str(e), 1) from None
    except ValueError as e:
        raise CrawllamaException(failure_message(e), 1) from None


def _unload_running_model(base_url: str, model: str) -> None:
    try:
        running = _ollama_get_json(base_url, "/api/ps", _OLLAMA_STATUS_TIMEOUT)
        loaded = {with_default_tag(name) for name in _ollama_model_names(running, include_aliases=True)}
    except Exception as e:
        raise CrawllamaException(failure_message(e), 1) from None

    if with_default_tag(model) not in loaded:
        console.print(f"[green][OK] Model '{model}' is not loaded, nothing to unload.[/green]")
        others = sorted(loaded)
        if others:
            console.print(f"[dim]Other loaded models: {', '.join(others)}[/dim]")
        return

    try:
        with OllamaSession() as session:
            unload_model(session.post, base_url, model, _OLLAMA_UNLOAD_TIMEOUT)
    except Exception as e:
        raise CrawllamaException(
            f"Could not unload '{model}'. {failure_message(e)}", 1
        ) from None
    console.print(f"[green][OK] Unloaded '{model}' from memory (Ollama keeps running).[/green]")
