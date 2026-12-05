"""Plugin system: allowlisted, SHA-256-verified extensions.

Modules:
    base          ``Plugin`` / ``PluginMetadata`` contract for plugin authors
    verification  allowlist + hash check (the only way plugin bytes are read)
    config        the ``plugins`` section of ``config.json``
    loader        discovery, execution of verified bytes, class lookup
    manager       ``PluginManager`` lifecycle, dependencies, tools/commands
    tools         ``PluginTool``: plugin tools under unique, router-safe names
    routing       let an agent consult plugin tools (one decision, one call)
"""
from core.plugins.base import Plugin, PluginError, PluginMetadata
from core.plugins.manager import PluginManager, get_plugin_manager
from core.plugins.tools import PluginTool
from core.plugins.verification import PluginVerificationError, plugin_sha256, verified_plugin_source

__all__ = [
    "Plugin",
    "PluginError",
    "PluginManager",
    "PluginMetadata",
    "PluginTool",
    "PluginVerificationError",
    "get_plugin_manager",
    "plugin_sha256",
    "verified_plugin_source",
]
