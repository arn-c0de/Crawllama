"""Unified lazy loading system for tools, plugins, and modules.

This module consolidates LazyLoader, ToolLoader, PluginLoader, and ResourceManager
into a single, coherent loading system.
"""
import importlib
import logging
import sys
import threading
from collections import OrderedDict
from collections.abc import Callable
from pathlib import Path
from typing import Any

from core.plugins.config import load_plugin_config
from core.plugins.loader import discover_plugins, exec_plugin_source, find_plugin_class, forget_module
from core.plugins.verification import verified_plugin_source
from utils.pending_loads import PendingLoads
from utils.singleton import lazy_singleton

logger = logging.getLogger("crawllama")

# Built-in tools: import location plus either a "func" or a "class" to load.
DEFAULT_TOOL_CONFIGS: dict[str, dict[str, Any]] = {
    "web_search": {"module": "tools.web_search", "func": "web_search", "heavy": False},
    "wiki_lookup": {"module": "tools.wiki_lookup", "func": "wiki_lookup", "heavy": False},
    # Load the local index and its encoder on demand
    "rag": {"module": "tools.rag", "class": "RAGManager", "heavy": True},
    "read_page": {"module": "tools.page_reader", "func": "read_page", "heavy": False},
}


class UnifiedLoader:
    """Unified loader for modules, tools, plugins, and resources."""

    def __init__(
        self, plugin_dir: str = "plugins", config_path: str = "config.json", *, max_cached_resources: int = 10
    ):
        """
        Initialize unified loader.

        Args:
            plugin_dir: Directory containing plugins
            config_path: Configuration with the plugin allowlist
            max_cached_resources: LRU capacity, zero disables retention
        """
        self.plugin_dir = Path(plugin_dir)
        self.config_path = Path(config_path)

        # Separate caches for different resource types
        self._module_cache: dict[str, Any] = {}
        self._tool_cache: dict[str, Any] = {}
        self._plugin_cache: dict[str, Any] = {}
        # Resources are kept in LRU order (least recently used first)
        self._resource_cache: OrderedDict[str, Any] = OrderedDict()
        self._max_cached_resources = max_cached_resources

        # Thread safety
        self._lock = threading.RLock()  # re-entrant: modules may use the loader while importing

        self._cache_lock = threading.RLock()
        self._tool_loads = PendingLoads(self._cache_lock)
        self._resource_loads = PendingLoads(self._cache_lock)

        # Tool configurations (per instance, so entries can be changed safely)
        self._tool_configs: dict[str, dict[str, Any]] = {
            name: dict(tool_config) for name, tool_config in DEFAULT_TOOL_CONFIGS.items()
        }

        logger.info(f"Unified loader initialized (plugin_dir={plugin_dir})")

    # ========== Module Loading ==========

    def load_module(self, module_path: str, reload: bool = False) -> Any:
        """
        Lazily load a Python module.

        Args:
            module_path: Module path (e.g., "tools.web_search")
            reload: Force reload even if cached

        Returns:
            Loaded module
        """
        # Everything under the plugin directory goes through load_plugin()
        # and its sha256 check: the package itself ("plugins", which would
        # run plugins/__init__.py) and nested modules are refused.
        for prefix in self._plugin_module_prefixes():
            if module_path == prefix or module_path.startswith(prefix + "."):
                name = module_path[len(prefix) + 1:]
                if not name or "." in name:
                    raise ValueError(f"Refusing to import '{module_path}': load plugins by name")
                return self.load_plugin(name, reload=reload)

        with self._lock:
            if module_path in self._module_cache and not reload:
                logger.debug(f"Using cached module: {module_path}")
                return self._module_cache[module_path]

            try:
                logger.info(f"Loading module: {module_path}")
                module = importlib.import_module(module_path)

                if reload and module_path in sys.modules:
                    module = importlib.reload(module)

                self._module_cache[module_path] = module
                return module

            except Exception as e:
                logger.error(f"Failed to load module '{module_path}': {e}")
                raise

    def _plugin_module_prefixes(self) -> set[str]:
        """Dotted import names that resolve into the plugin directory."""
        prefixes = {self.plugin_dir.name}
        try:
            relative = self.plugin_dir.resolve().relative_to(Path.cwd().resolve())
            if relative.parts:
                prefixes.add(".".join(relative.parts))
        except ValueError:  # plugin_dir outside the working directory
            pass
        return prefixes

    def load_class(self, module_path: str, class_name: str) -> type:
        """
        Lazily load a class from a module.

        Args:
            module_path: Module path
            class_name: Class name to load

        Returns:
            Class type
        """
        module = self.load_module(module_path)
        return getattr(module, class_name)

    def load_function(self, module_path: str, func_name: str) -> Callable:
        """
        Lazily load a function from a module.

        Args:
            module_path: Module path
            func_name: Function name

        Returns:
            Function callable
        """
        module = self.load_module(module_path)
        return getattr(module, func_name)

    # ========== Tool Loading ==========

    def get_tool(self, tool_name: str, **kwargs) -> Any:
        """
        Get tool by name, loading it lazily if not already loaded.

        Args:
            tool_name: Name of the tool
            **kwargs: Arguments for tool initialization

        Returns:
            Tool instance or function
        """
        with self._cache_lock:
            if tool_name in self._tool_cache:
                return self._tool_cache[tool_name]
            if tool_name not in self._tool_configs:
                raise ValueError(f"Unknown tool: {tool_name}")
            config = self._tool_configs[tool_name].copy()

            def create():
                if "class" in config:
                    return self.load_class(config["module"], config["class"])(**kwargs)
                if "func" in config:
                    return self.load_function(config["module"], config["func"])
                raise ValueError(f"Tool config for '{tool_name}' needs a 'class' or 'func' entry")

            def publish(tool):
                self._tool_cache[tool_name] = tool

            load = self._tool_loads.reserve(tool_name, create, publish)
        return load()

    def is_tool_loaded(self, tool_name: str) -> bool:
        with self._cache_lock:
            return tool_name in self._tool_cache

    def unload_tool(self, tool_name: str) -> None:
        with self._cache_lock:
            self._tool_loads.invalidate(tool_name)
            self._tool_cache.pop(tool_name, None)

    def get_loaded_tools(self) -> list[str]:
        with self._cache_lock:
            return list(self._tool_cache)

    def preload_heavy_tools(self):
        """Preload heavy tools during startup."""
        heavy_tools = [
            name for name, config in self._tool_configs.items()
            if config.get("heavy", False)
        ]

        logger.info(f"Preloading {len(heavy_tools)} heavy tools")

        for tool_name in heavy_tools:
            try:
                self.get_tool(tool_name)
            except Exception as e:
                logger.warning(f"Failed to preload '{tool_name}': {e}")

    # ========== Plugin Loading ==========

    def discover_plugins(self) -> list[str]:
        """
        Discover available plugins in plugin directory.

        Returns:
            List of plugin names
        """
        return discover_plugins(self.plugin_dir)

    def load_plugin(self, plugin_name: str, reload: bool = False) -> Any:
        """
        Load a plugin by name.

        Args:
            plugin_name: Plugin name (filename without .py)
            reload: Force reload

        Returns:
            Plugin module
        """
        with self._lock:
            if reload:
                self.unload_plugin(plugin_name)
            if plugin_name in self._plugin_cache:
                return self._plugin_cache[plugin_name]

            try:
                settings = load_plugin_config(self.config_path).get(plugin_name)
                source = verified_plugin_source(self.plugin_dir, plugin_name, settings)
                plugin = exec_plugin_source(
                    self.plugin_dir / f"{plugin_name}.py",
                    source,
                    f"{self.plugin_dir.name}.{plugin_name}",
                )

                self._plugin_cache[plugin_name] = plugin
                logger.info(f"Loaded plugin: {plugin_name}")
                return plugin

            except Exception as e:
                logger.error(f"Failed to load plugin '{plugin_name}': {e}")
                raise

    def get_plugin(self, plugin_name: str) -> Any:
        """Get plugin, loading if necessary."""
        return self.load_plugin(plugin_name)

    def unload_plugin(self, plugin_name: str):
        """Unload a plugin."""
        with self._lock:
            if plugin_name in self._plugin_cache:
                plugin = self._plugin_cache.pop(plugin_name)
                try:
                    # Call cleanup if available; a failing cleanup must not
                    # leave the plugin cached and importable.
                    if hasattr(plugin, "cleanup_plugin"):
                        plugin.cleanup_plugin()
                except Exception as e:
                    logger.error(f"Cleanup of plugin '{plugin_name}' failed: {e}")
                finally:
                    forget_module(plugin)
                logger.info(f"Unloaded plugin: {plugin_name}")

    def reload_plugin(self, plugin_name: str) -> Any:
        """Reload a plugin."""
        return self.load_plugin(plugin_name, reload=True)

    def get_loaded_plugins(self) -> list[str]:
        """Get list of loaded plugins."""
        with self._lock:
            return list(self._plugin_cache)

    def find_plugin_class(self, plugin_module: Any, base_class: type) -> type | None:
        """
        Find a class in plugin module that inherits from base_class.

        Args:
            plugin_module: Plugin module
            base_class: Base class to search for

        Returns:
            Plugin class or None
        """
        return find_plugin_class(plugin_module, base_class)

    # ========== Resource Management ==========

    def get_resource(
        self,
        resource_name: str,
        loader_func: Callable[[], Any]
    ) -> Any:
        """
        Get resource, loading lazily if needed with LRU eviction.

        Args:
            resource_name: Resource identifier
            loader_func: Function to load resource if not cached

        Returns:
            Resource
        """
        with self._cache_lock:
            # Check cache
            if resource_name in self._resource_cache:
                self._resource_cache.move_to_end(resource_name)  # most recently used
                return self._resource_cache[resource_name]

            def publish(resource):
                if self._max_cached_resources <= 0:
                    return
                while len(self._resource_cache) >= self._max_cached_resources:
                    self._resource_cache.popitem(last=False)
                self._resource_cache[resource_name] = resource

            load = self._resource_loads.reserve(resource_name, loader_func, publish)
        return load()

    def clear_module(self, module_path: str) -> None:
        """Forget a single cached import without unloading unrelated modules."""
        with self._lock:
            self._module_cache.pop(module_path, None)

    # ========== Cache Management ==========

    def clear_cache(self, cache_type: str | None = None):
        """
        Clear loader cache.

        Args:
            cache_type: Cache type to clear ('modules', 'tools', 'plugins',
                       'resources', or None for all)
        """
        if cache_type in (None, "modules", "plugins"):
            with self._lock:
                if cache_type in (None, "plugins"):
                    for plugin_name in list(self._plugin_cache):
                        self.unload_plugin(plugin_name)
                if cache_type in (None, "modules"):
                    self._module_cache.clear()
        with self._cache_lock:
            if cache_type in (None, "tools"):
                self._tool_loads.invalidate()
                self._tool_cache.clear()
            if cache_type in (None, "resources"):
                self._resource_loads.invalidate()
                self._resource_cache.clear()

    def get_cache_stats(self) -> dict[str, int]:
        """Get cache statistics."""
        with self._lock, self._cache_lock:
            return {
                "modules": len(self._module_cache),
                "tools": len(self._tool_cache),
                "plugins": len(self._plugin_cache),
                "resources": len(self._resource_cache)
            }


# ========== Global Instance ==========


@lazy_singleton
def get_unified_loader() -> UnifiedLoader:
    """Get or create global unified loader instance."""
    return UnifiedLoader()
