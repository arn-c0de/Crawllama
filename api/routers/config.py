"""Configuration endpoints (GET / PATCH /config, admin only)."""
from copy import deepcopy
from typing import Any

from fastapi import APIRouter, HTTPException, status

from api import app_config
from api.app_config import config, config_lock
from api.dependencies import ADMIN_READ, ADMIN_WRITE
from api.errors import http_errors
from api.models import ConfigUpdateRequest
from api.validation import filter_sensitive_config
from api.worker_queue import run_serialized
from utils.config_file import (
    ConfigConflict,
    locked_config,
    read_config_snapshot,
    same_setting,
    stage_config,
    validate_setting,
)
from utils.private_files import private_file_writer

router = APIRouter()


def _read_filtered_config() -> dict:
    with config_lock:
        return filter_sensitive_config(config)


@router.get("/config", dependencies=ADMIN_READ)
async def get_config():
    """Get current configuration (sensitive values redacted)."""
    with http_errors("Failed to get config"):
        filtered_config = await run_serialized(config_lock, _read_filtered_config)

        return {
            "status": "success",
            "data": filtered_config,
            "note": "Sensitive values are redacted for security"
        }


def _is_compatible_config_value(current: Any, new: Any) -> bool:
    """A new config value must keep the type of the existing one (int may become float)."""
    if current is None:
        return True
    if isinstance(current, bool) or isinstance(new, bool):
        return isinstance(current, bool) and isinstance(new, bool)
    if isinstance(current, (int, float)):
        return isinstance(new, (int, float))
    return isinstance(new, type(current))


def _accepts_setting(request: ConfigUpdateRequest, current: Any) -> bool:
    if (request.category, request.key) == ("llm", "keep_alive"):
        # Ollama accepts a duration string, seconds, or its server default.
        allowed_types = (str, int, type(None))
        return type(current) in allowed_types and type(request.value) in allowed_types
    return _is_compatible_config_value(current, request.value)


# Keys that name filesystem locations. Changing them over the API would let an
# API admin make the server read or write arbitrary files as its OS user (e.g.
# point logging.file at a shell profile). They can only be edited in
# config.json on the host.
_FILESYSTEM_CATEGORIES = frozenset({"paths", "plugins"})
_FILESYSTEM_KEYS = frozenset({("logging", "file"), ("memory", "file_path")})


def _is_filesystem_key(category: str, key: str) -> bool:
    return category in _FILESYSTEM_CATEGORIES or (category, key) in _FILESYSTEM_KEYS


def _validate_config_update(request: ConfigUpdateRequest) -> None:
    """Raise an HTTPException unless the update targets an existing key with a compatible value."""
    if _is_filesystem_key(request.category, request.key):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=f"{request.category}.{request.key} can only be changed in the host configuration"
        )

    if not app_config.CONFIG_LOADED_FROM_FILE:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="config.json could not be loaded at startup; refusing to overwrite it"
        )

    if request.category not in config or not isinstance(config[request.category], dict):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Invalid category: {request.category}"
        )

    if request.key not in config[request.category]:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Invalid key: {request.key} in category {request.category}"
        )

    current_value = config[request.category][request.key]
    if not _accepts_setting(request, current_value):
        expected_type = type(current_value).__name__
        if (request.category, request.key) == ("llm", "keep_alive"):
            expected_type = "a duration string, integer seconds, or null"
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Invalid value type for {request.category}.{request.key}: "
                   f"expected {expected_type}"
        )

    try:
        validate_setting(request.category, request.key, request.value)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=f"Invalid setting: {exc}") from exc


def _persist_setting(request: ConfigUpdateRequest) -> Any:
    """Merge one setting under the same cross-process lock used by the CLI."""
    category, key = request.category, request.key
    value = deepcopy(request.value)
    with locked_config("config.json") as path:
        try:
            updated, revision = read_config_snapshot(path)
        except (OSError, ValueError) as exc:
            raise ConfigConflict("Cannot read configuration") from exc
        section = updated.get(category)
        if not isinstance(section, dict) or key not in section:
            raise ConfigConflict("Setting removed on host")
        current = section[key]
        if not same_setting(current, config[category][key]) and not same_setting(current, value):
            raise ConfigConflict("Setting changed on host")
        section[key] = value
        with private_file_writer(path) as stream:
            stage_config(stream, updated, path, revision)
    return value


def _update_and_write_config(request: ConfigUpdateRequest) -> None:
    """Publish to the running API only after replacing the file successfully."""
    with config_lock:
        _validate_config_update(request)
        try:
            value = _persist_setting(request)
        except ConfigConflict as exc:
            raise HTTPException(
                status_code=409, detail="Configuration is busy, unreadable or has changed on the host"
            ) from exc
        except (ValueError, TypeError, RecursionError) as exc:
            raise HTTPException(status_code=400, detail="Configuration requires finite JSON values") from exc
        config[request.category][request.key] = value


@router.patch("/config", dependencies=ADMIN_WRITE)
async def update_config(request: ConfigUpdateRequest):
    """Update configuration setting. (Admin only)"""
    with http_errors("Failed to update configuration. Please check your input."):
        await run_serialized(config_lock, _update_and_write_config, request)

        # Never echo the submitted value.  PATCH is allowed to update keys
        # whose names contain credentials, and the request/response may be
        # recorded by reverse proxies or client-side tooling.  Keep the
        # response policy identical to GET /config.
        category = filter_sensitive_config({request.category: {request.key: request.value}})[request.category]
        updated_value = category[request.key] if isinstance(category, dict) else category
        return {
            "status": "success",
            "message": f"Updated {request.category}.{request.key}",
            "category": request.category,
            "key": request.key,
            "value": updated_value,
            "note": "Restart API for changes to take effect"
        }
