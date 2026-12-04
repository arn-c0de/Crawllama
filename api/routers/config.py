"""Configuration endpoints (GET / PATCH /config, admin only)."""
import asyncio
import json
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, status

from api import app_config
from api.app_config import config, config_lock
from api.dependencies import check_rate_limit, verify_csrf_token, verify_role
from api.errors import http_errors
from api.models import ConfigUpdateRequest
from api.validation import filter_sensitive_config
from core.rbac_manager import Role
from utils.private_files import private_file_writer

router = APIRouter()


@router.get("/config", dependencies=[Depends(check_rate_limit), Depends(verify_role(Role.ADMIN))])
async def get_config():
    """Get current configuration (sensitive values redacted)."""
    with http_errors("Failed to get config"):
        with config_lock:
            filtered_config = filter_sensitive_config(config)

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


@router.patch("/config", dependencies=[Depends(check_rate_limit), Depends(verify_csrf_token), Depends(verify_role(Role.ADMIN))])
async def update_config(request: ConfigUpdateRequest):
    """Update configuration setting. (Admin only)"""
    with http_errors("Failed to update configuration. Please check your input."):
        # Thread-safe config update; the write is atomic (tmp + rename) so a
        # crash cannot truncate config.json, and runs off the event loop.
        # The file is written from a copy first and the live config is only
        # changed once the write succeeded.
        def _update_and_write_config():
            with config_lock:
                _validate_config_update(request)
                # Start from the file as it is now, not the startup snapshot:
                # host edits since startup (e.g. a plugin's new sha256 before
                # /plugins/{name}/reload) must survive an API update.
                try:
                    with open("config.json", encoding="utf-8") as current_file:
                        updated = json.load(current_file)
                except (OSError, ValueError) as exc:
                    raise HTTPException(
                        status_code=status.HTTP_409_CONFLICT,
                        detail="config.json could not be read; refusing to overwrite it",
                    ) from exc
                if not isinstance(updated, dict):
                    raise HTTPException(
                        status_code=status.HTTP_409_CONFLICT,
                        detail="config.json is not a JSON object; refusing to overwrite it",
                    )
                section = updated.get(request.category)
                if (not isinstance(section, dict) or request.key not in section
                        or not _accepts_setting(request, section[request.key])):
                    raise HTTPException(
                        status_code=status.HTTP_409_CONFLICT,
                        detail=f"config.json setting {request.category}.{request.key} changed on the host",
                    )
                section[request.key] = request.value
                with private_file_writer("config.json") as f:
                    try:
                        json.dump(updated, f, indent=2, allow_nan=False)
                    except ValueError as exc:
                        raise HTTPException(status_code=400, detail="Configuration requires finite JSON values") from exc
                config[request.category][request.key] = request.value

        await asyncio.to_thread(_update_and_write_config)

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
