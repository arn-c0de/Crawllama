"""Plugin management and tool listing endpoints."""

from fastapi import APIRouter, Depends, status

from api.dependencies import ADMIN_WRITE, check_rate_limit
from api.errors import http_errors
from api.validation import validate_plugin_name
from api.worker_queue import run_serialized
from core.plugins import get_plugin_manager
from core.unified_loader import get_unified_loader

router = APIRouter()
_PLUGIN_QUEUE = object()


def _plugin_snapshot() -> dict:
    manager = get_plugin_manager()
    available = manager.discover_plugins()
    info = manager.get_all_plugin_info()
    return {
        "available": available,
        "loaded": list(info),
        "plugins": info,
        "count": {"available": len(available), "loaded": len(info)},
    }


@router.get("/plugins", dependencies=[Depends(check_rate_limit)])
async def list_plugins():
    """List available plugins."""
    with http_errors("Failed to list plugins"):
        return await run_serialized(_PLUGIN_QUEUE, _plugin_snapshot)


@router.post("/plugins/{plugin_name}/load", dependencies=ADMIN_WRITE)
async def load_plugin(plugin_name: str):
    """Load an allowlisted, SHA-256-verified plugin dynamically. (Admin only)"""
    with http_errors(
        "Failed to load plugin. Ensure it is enabled in config.json with a matching sha256.",
        status.HTTP_400_BAD_REQUEST,
    ):
        # Validate plugin name to prevent path traversal
        plugin_name = validate_plugin_name(plugin_name)

        plugin = await run_serialized(_PLUGIN_QUEUE, lambda: get_plugin_manager().load_plugin(plugin_name))
        if plugin is None:
            raise ValueError(f"Plugin '{plugin_name}' was refused or failed verification")

        return {
            "status": "loaded",
            "plugin": plugin_name,
            "message": f"Plugin '{plugin_name}' loaded successfully"
        }


@router.post("/plugins/{plugin_name}/unload", dependencies=ADMIN_WRITE)
async def unload_plugin(plugin_name: str):
    """Unload a plugin. (Admin only)"""
    with http_errors(
        "Failed to unload plugin. Please check if the plugin is loaded.",
        status.HTTP_400_BAD_REQUEST,
    ):
        # Validate plugin name to prevent path traversal
        plugin_name = validate_plugin_name(plugin_name)

        if not await run_serialized(_PLUGIN_QUEUE, lambda: get_plugin_manager().unload_plugin(plugin_name)):
            raise ValueError(f"Plugin '{plugin_name}' is not loaded")

        return {
            "status": "unloaded",
            "plugin": plugin_name,
            "message": f"Plugin '{plugin_name}' unloaded successfully"
        }


@router.post("/plugins/{plugin_name}/reload", dependencies=ADMIN_WRITE)
async def reload_plugin(plugin_name: str):
    """Re-read config.json and reload a plugin (new sha256 after an update). (Admin only)"""
    with http_errors(
        "Failed to reload plugin. Ensure it is enabled in config.json with a matching sha256.",
        status.HTTP_400_BAD_REQUEST,
    ):
        plugin_name = validate_plugin_name(plugin_name)

        plugin, failed = await run_serialized(
            _PLUGIN_QUEUE, lambda: get_plugin_manager().reload_plugin_with_result(plugin_name)
        )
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
        loaded_tools = await run_serialized(
            get_unified_loader, lambda: get_unified_loader().get_loaded_tools()
        )
        return {
            "loaded": loaded_tools,
            "count": len(loaded_tools)
        }

