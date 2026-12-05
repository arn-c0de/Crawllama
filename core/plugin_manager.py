"""Backward-compatible entry point; the plugin system lives in :mod:`core.plugins`."""
from core.plugins import (
    Plugin,
    PluginError,
    PluginManager,
    PluginMetadata,
    PluginVerificationError,
    get_plugin_manager,
)

__all__ = [
    "Plugin",
    "PluginError",
    "PluginManager",
    "PluginMetadata",
    "PluginVerificationError",
    "get_plugin_manager",
]
