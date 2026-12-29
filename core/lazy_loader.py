"""Lazy loading system for tools, plugins, and heavy dependencies.

DEPRECATED: This module is deprecated in favor of core.unified_loader.
It is kept for backwards compatibility but will be removed in a future version.
Use core.unified_loader.get_unified_loader() instead.
"""
import logging
import warnings
from collections.abc import Callable
from typing import Any

# Import from new unified system
from core.unified_loader import UnifiedLoader, get_unified_loader
from utils.singleton import lazy_singleton

logger = logging.getLogger("crawllama")


def _warn_deprecated(name: str, replacement: str, stacklevel: int = 3) -> None:
    """Emit the deprecation warning for *name*, attributed to the caller's caller."""
    warnings.warn(f"{name} is deprecated. Use {replacement} instead.", DeprecationWarning, stacklevel=stacklevel)


class _SharedLoader:
    """Follow replacement of the process-wide loader after a registry reset."""

    @property
    def _loader(self) -> UnifiedLoader:
        return get_unified_loader()


# ========== Backwards Compatibility Classes ==========

class LazyLoader(_SharedLoader):
    """
    Lazy loader for modules and components.
    
    DEPRECATED: Use UnifiedLoader from core.unified_loader instead.
    """

    def __init__(self):
        """Initialize lazy loader with cache."""
        _warn_deprecated("LazyLoader", "UnifiedLoader from core.unified_loader")
        logger.info("LazyLoader initialized (deprecated wrapper)")

    def load_module(self, module_path: str, reload: bool = False) -> Any:
        """Lazily load a Python module."""
        return self._loader.load_module(module_path, reload)

    def load_class(self, module_path: str, class_name: str) -> type:
        """Lazily load a class from a module."""
        return self._loader.load_class(module_path, class_name)

    def load_function(self, module_path: str, func_name: str) -> Callable:
        """Lazily load a function from a module."""
        return self._loader.load_function(module_path, func_name)

    def clear_cache(self, module_path: str | None = None):
        """Clear loader cache."""
        if module_path is None:
            self._loader.clear_cache("modules")
        else:
            self._loader.clear_module(module_path)


class ToolLoader(_SharedLoader):
    """
    Lazy loader specifically for tools.
    
    DEPRECATED: Use UnifiedLoader from core.unified_loader instead.
    """

    def __init__(self):
        """Initialize tool loader."""
        _warn_deprecated("ToolLoader", "UnifiedLoader from core.unified_loader")
        logger.info("ToolLoader initialized (deprecated wrapper)")

    def get_tool(self, tool_name: str, **kwargs) -> Any:
        """Get tool by name, loading it lazily if not already loaded."""
        return self._loader.get_tool(tool_name, **kwargs)

    def is_tool_loaded(self, tool_name: str) -> bool:
        """Check if tool is already loaded."""
        return self._loader.is_tool_loaded(tool_name)

    def unload_tool(self, tool_name: str):
        """Unload a tool from cache."""
        self._loader.unload_tool(tool_name)

    def get_loaded_tools(self) -> list:
        """Get list of currently loaded tools."""
        return self._loader.get_loaded_tools()

    def preload_heavy_tools(self):
        """Preload heavy tools during startup."""
        self._loader.preload_heavy_tools()


class PluginLoader(_SharedLoader):
    """
    Lazy loader for plugins.
    
    DEPRECATED: Use UnifiedLoader from core.unified_loader instead.
    """

    def __init__(self, plugin_dir: str = "plugins"):
        """Initialize plugin loader."""
        _warn_deprecated("PluginLoader", "UnifiedLoader from core.unified_loader")
        self._custom = UnifiedLoader(plugin_dir=plugin_dir) if plugin_dir != "plugins" else None

    @property
    def _loader(self) -> UnifiedLoader:
        return self._custom or super()._loader

    def discover_plugins(self) -> list:
        """Discover available plugins in plugin directory."""
        return self._loader.discover_plugins()

    def load_plugin(self, plugin_name: str, reload: bool = False) -> Any:
        """Load a plugin by name."""
        return self._loader.load_plugin(plugin_name, reload)

    def get_plugin(self, plugin_name: str) -> Any:
        """Get plugin, loading if necessary."""
        return self._loader.get_plugin(plugin_name)

    def unload_plugin(self, plugin_name: str):
        """Unload a plugin."""
        self._loader.unload_plugin(plugin_name)

    def reload_plugin(self, plugin_name: str) -> Any:
        """Reload a plugin."""
        return self._loader.reload_plugin(plugin_name)

    def get_loaded_plugins(self) -> list:
        """Get list of loaded plugins."""
        return self._loader.get_loaded_plugins()


class ResourceManager:
    """
    Manage lazy-loaded resources with memory awareness.
    
    DEPRECATED: Use UnifiedLoader.get_resource() instead.
    """

    def __init__(self, max_cached_items: int = 10):
        """Initialize resource manager."""
        _warn_deprecated("ResourceManager", "UnifiedLoader.get_resource()")
        self._loader = UnifiedLoader(max_cached_resources=max_cached_items)
        logger.info(f"ResourceManager initialized (deprecated wrapper, max_cached={max_cached_items})")

    def get_resource(self, resource_name: str, loader_func: Callable[[], Any]) -> Any:
        """Get resource, loading lazily if needed."""
        return self._loader.get_resource(resource_name, loader_func)

    def clear_cache(self):
        """Clear all cached resources."""
        self._loader.clear_cache("resources")


# ========== Global instances (deprecated) ==========

_tool_loader = lazy_singleton(ToolLoader)
_plugin_loader = lazy_singleton(PluginLoader)


def get_tool_loader() -> ToolLoader:
    """
    Get global tool loader instance.
    
    DEPRECATED: Use get_unified_loader() from core.unified_loader instead.
    """
    _warn_deprecated("get_tool_loader()", "get_unified_loader() from core.unified_loader")
    return _tool_loader()


def get_plugin_loader() -> PluginLoader:
    """
    Get global plugin loader instance.
    
    DEPRECATED: Use get_unified_loader() from core.unified_loader instead.
    """
    _warn_deprecated("get_plugin_loader()", "get_unified_loader() from core.unified_loader")
    return _plugin_loader()

