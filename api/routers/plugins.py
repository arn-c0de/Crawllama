"""Plugin management and tool listing endpoints."""

import asyncio

from fastapi import APIRouter, Depends, status

from api.dependencies import (
    check_rate_limit,
    verify_csrf_token,
    verify_role,
)
from api.errors import http_errors
from api.validation import validate_plugin_name
from core.plugin_manager import get_plugin_manager
from core.rbac_manager import Role
from core.unified_loader import get_unified_loader

router = APIRouter()


@router.get("/plugins", dependencies=[Depends(check_rate_limit)])
async def list_plugins():
    """List available plugins."""
    with http_errors("Failed to list plugins"):
        manager = get_plugin_manager()
        available = await asyncio.to_thread(manager.discover_plugins)
        loaded = manager.get_loaded_plugins()

        return {
            "available": available,
            "loaded": loaded,
            "plugins": await asyncio.to_thread(manager.get_all_plugin_info),
            "count": {
                "available": len(available),
                "loaded": len(loaded)
            }
        }


@router.post("/plugins/{plugin_name}/load", dependencies=[Depends(check_rate_limit), Depends(verify_csrf_token), Depends(verify_role(Role.ADMIN))])
async def load_plugin(plugin_name: str):
    """Load an allowlisted, SHA-256-verified plugin dynamically. (Admin only)"""
    with http_errors(
        "Failed to load plugin. Ensure it is enabled in config.json with a matching sha256.",
        status.HTTP_400_BAD_REQUEST,
    ):
        # Validate plugin name to prevent path traversal
        plugin_name = validate_plugin_name(plugin_name)

        manager = get_plugin_manager()
        plugin = await asyncio.to_thread(manager.load_plugin, plugin_name)
        if plugin is None:
            raise ValueError(f"Plugin '{plugin_name}' was refused or failed verification")

        return {
            "status": "loaded",
            "plugin": plugin_name,
            "message": f"Plugin '{plugin_name}' loaded successfully"
        }


@router.post("/plugins/{plugin_name}/unload", dependencies=[Depends(check_rate_limit), Depends(verify_csrf_token), Depends(verify_role(Role.ADMIN))])
async def unload_plugin(plugin_name: str):
    """Unload a plugin. (Admin only)"""
    with http_errors(
        "Failed to unload plugin. Please check if the plugin is loaded.",
        status.HTTP_400_BAD_REQUEST,
    ):
        # Validate plugin name to prevent path traversal
        plugin_name = validate_plugin_name(plugin_name)

        manager = get_plugin_manager()
        if not await asyncio.to_thread(manager.unload_plugin, plugin_name):
            raise ValueError(f"Plugin '{plugin_name}' is not loaded")

        return {
            "status": "unloaded",
            "plugin": plugin_name,
            "message": f"Plugin '{plugin_name}' unloaded successfully"
        }


@router.post("/plugins/{plugin_name}/reload", dependencies=[Depends(check_rate_limit), Depends(verify_csrf_token), Depends(verify_role(Role.ADMIN))])
async def reload_plugin(plugin_name: str):
    """Re-read config.json and reload a plugin (new sha256 after an update). (Admin only)"""
    with http_errors(
        "Failed to reload plugin. Ensure it is enabled in config.json with a matching sha256.",
        status.HTTP_400_BAD_REQUEST,
    ):
        plugin_name = validate_plugin_name(plugin_name)

        manager = get_plugin_manager()
        plugin, failed = await asyncio.to_thread(manager.reload_plugin_with_result, plugin_name)
        if plugin is None:
            raise ValueError(f"Plugin '{plugin_name}' was refused or failed verification")

        message = f"Plugin '{plugin_name}' reloaded successfully"
        if failed:
            message += f"; dependent plugins failed to load: {', '.join(failed)}"
        return {
            "status": "reloaded",
            "plugin": plugin_name,
            "failed_dependents": failed,
            "message": message,
        }


@router.get("/tools", dependencies=[Depends(check_rate_limit)])
async def list_tools():
    """List loaded tools."""
    with http_errors("Failed to list tools"):
        loader = get_unified_loader()

        loaded_tools = loader.get_loaded_tools()
        return {
            "loaded": loaded_tools,
            "count": len(loaded_tools)
        }

