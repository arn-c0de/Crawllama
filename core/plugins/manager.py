"""Lifecycle management for instance plugins (``Plugin`` subclasses)."""
import logging
import threading
import types
from collections.abc import Callable
from dataclasses import replace
from functools import partial
from pathlib import Path
from typing import Any

from core.plugins.base import Plugin, PluginError
from core.plugins.config import enabled_plugin_names, load_plugin_config
from core.plugins.loader import (
    PLUGIN_NAMESPACE,
    discover_plugins,
    exec_plugin_source,
    find_plugin_class,
    forget_module,
)
from core.plugins.tools import PluginTool, build_plugin_tools
from core.plugins.verification import verified_plugin_source
from utils.singleton import lazy_singleton

logger = logging.getLogger("crawllama")


class PluginManager:
    """Load, track and unload allowlisted, SHA-256-verified plugins.

    Thread-safe: every state change happens under one re-entrant lock, so the
    API can load/unload while the agent collects tools. Failures never raise
    out of the public methods; :meth:`load_plugin` returns ``None`` and the
    reason is kept in :meth:`get_load_errors`.
    """

    def __init__(self, plugin_dir: str | Path = "plugins", config_path: str | Path = "config.json"):
        self.plugin_dir = Path(plugin_dir)
        self.config_path = config_path

        self._plugins: dict[str, Plugin] = {}
        self._plugin_modules: dict[str, types.ModuleType] = {}
        self._load_errors: dict[str, str] = {}
        self.last_reload_failed_dependents: list[str] = []
        self._lock = threading.RLock()

        self.config = self._load_config()
        self.plugin_dir.mkdir(exist_ok=True)
        logger.info(f"Plugin manager initialized: {self.plugin_dir}")

    # ---------- configuration / discovery ----------

    def _load_config(self) -> dict[str, dict[str, Any]]:
        return load_plugin_config(self.config_path)

    def reload_config(self, config_path: str | Path | None = None) -> None:
        """Re-read ``config.json`` (allowlist, hashes, plugin options)."""
        with self._lock:
            if config_path is not None:
                self.config_path = config_path
            self.config = self._load_config()

    def discover_plugins(self) -> list[str]:
        """Names of all plugin files in the plugin directory."""
        return discover_plugins(self.plugin_dir)

    # ---------- lifecycle ----------

    def load_plugin(self, plugin_name: str, auto_initialize: bool = True) -> Plugin | None:
        """Verify, execute and instantiate a plugin; ``None`` if refused or broken.

        Plugins listed in the metadata's ``dependencies`` are loaded first (they
        must be allowlisted as well); a dependency cycle refuses the load.
        """
        with self._lock:
            return self._load(plugin_name, auto_initialize, loading=())

    def _load(self, plugin_name: str, auto_initialize: bool, loading: tuple[str, ...]) -> Plugin | None:
        if plugin_name in self._plugins:
            logger.debug(f"Plugin '{plugin_name}' already loaded")
            return self._plugins[plugin_name]

        plugin_config = self.config.get(plugin_name)
        module: types.ModuleType | None = None
        instance: Plugin | None = None
        try:
            if plugin_name in loading:
                raise PluginError(f"dependency cycle: {' -> '.join((*loading, plugin_name))}")

            source = verified_plugin_source(self.plugin_dir, plugin_name, plugin_config)
            module = exec_plugin_source(
                self.plugin_dir / f"{plugin_name}.py", source, f"{PLUGIN_NAMESPACE}.{plugin_name}"
            )

            plugin_class = find_plugin_class(module, Plugin)
            if plugin_class is None:
                raise PluginError("no Plugin subclass found")
            instance = plugin_class()

            for dependency in instance.get_metadata().dependencies:
                if self._load(dependency, auto_initialize, (*loading, plugin_name)) is None:
                    reason = self._load_errors.get(dependency, "unknown error")
                    raise PluginError(f"dependency '{dependency}' could not be loaded ({reason})")

            if auto_initialize:
                instance.initialize(dict(plugin_config))

        except Exception as e:
            self._load_errors[plugin_name] = f"{type(e).__name__}: {e}"
            logger.error(f"Failed to load plugin '{plugin_name}': {e}")
            self._discard(plugin_name, module, instance)
            return None

        # Register only once fully initialized: a half-loaded plugin is never visible.
        self._plugins[plugin_name] = instance
        self._plugin_modules[plugin_name] = module
        self._load_errors.pop(plugin_name, None)
        logger.info(f"Loaded plugin: {plugin_name}")
        return instance

    def unload_plugin(self, plugin_name: str) -> bool:
        """Shut down and forget a plugin. Returns whether it was loaded.

        Plugins that declare it as a dependency are unloaded first.
        """
        with self._lock:
            if plugin_name not in self._plugins:
                logger.warning(f"Plugin '{plugin_name}' not loaded")
                return False
            for dependent in self._dependents_of(plugin_name):
                self.unload_plugin(dependent)
            instance = self._plugins.pop(plugin_name)
            module = self._plugin_modules.pop(plugin_name, None)
            self._discard(plugin_name, module, instance)
            logger.info(f"Unloaded plugin: {plugin_name}")
            return True

    def reload_plugin(self, plugin_name: str) -> Plugin | None:
        """Unload, re-read the config (new sha256 / enabled flag) and load again.

        Returns the reloaded plugin, or None if it could not be loaded.
        Dependents that fail to load again do not turn a successful reload
        into a failure: their names are in :attr:`last_reload_failed_dependents`
        and their reasons in :meth:`get_load_errors`.
        """
        plugin, _ = self.reload_plugin_with_result(plugin_name)
        return plugin

    def reload_plugin_with_result(self, plugin_name: str) -> tuple[Plugin | None, list[str]]:
        """Return the plugin and the failed dependents from this reload."""
        with self._lock:
            failed: list[str] = []
            self.last_reload_failed_dependents = failed
            previous = {name: plugin.enabled for name, plugin in self._plugins.items()}
            if plugin_name in previous:
                self.unload_plugin(plugin_name)
            dependents = [name for name in previous if name != plugin_name and name not in self._plugins]
            self.reload_config()
            plugin = self.load_plugin(plugin_name)
            if plugin is None:
                return None, failed
            if plugin_name in previous:
                plugin.enabled = previous[plugin_name]
            for name in dependents:
                if self.config.get(name, {}).get("enabled") is not True:
                    continue
                restored = self.load_plugin(name)
                if restored is not None:
                    restored.enabled = previous[name]
                else:
                    failed.append(name)
                    logger.warning(f"Dependent plugin '{name}' failed to load after reloading '{plugin_name}'")
            return plugin, failed.copy()

    def load_all_enabled_plugins(self) -> dict[str, bool]:
        """Load every plugin enabled in the config; returns ``name -> loaded``."""
        with self._lock:
            results = {name: self.load_plugin(name) is not None for name in enabled_plugin_names(self.config)}
        logger.info(f"Loaded {len(self._plugins)} plugins")
        return results

    def shutdown_all(self) -> None:
        """Unload every plugin (dependents before their dependencies)."""
        with self._lock:
            for name in reversed(list(self._plugins)):
                if name in self._plugins:
                    self.unload_plugin(name)

    def _discard(self, plugin_name: str, module: types.ModuleType | None, instance: Plugin | None) -> None:
        """Run shutdown hooks; errors are logged, never propagated."""
        hooks: list[Callable[[], Any]] = []
        if instance is not None:
            hooks.append(instance.shutdown)
        if module is not None and callable(getattr(module, "cleanup_plugin", None)):
            hooks.append(module.cleanup_plugin)
        for hook in hooks:
            try:
                hook()
            except Exception as e:
                logger.error(f"Error during shutdown of plugin '{plugin_name}': {e}")
        if module is not None:
            forget_module(module)

    def _dependents_of(self, plugin_name: str) -> list[str]:
        return [
            name for name, plugin in self._plugins.items()
            if name != plugin_name and plugin_name in self._safe_metadata(plugin).get("dependencies", [])
        ]

    # ---------- state ----------

    def get_plugin(self, plugin_name: str) -> Plugin | None:
        return self._plugins.get(plugin_name)

    def get_loaded_plugins(self) -> list[str]:
        return list(self._plugins)

    def get_load_errors(self) -> dict[str, str]:
        """Last load failure per plugin name (cleared on a successful load)."""
        return dict(self._load_errors)

    def enable_plugin(self, plugin_name: str) -> None:
        self._set_enabled(plugin_name, True)

    def disable_plugin(self, plugin_name: str) -> None:
        self._set_enabled(plugin_name, False)

    def _set_enabled(self, plugin_name: str, enabled: bool) -> None:
        with self._lock:
            plugin = self._plugins.get(plugin_name)
            if plugin is None:
                return
            plugin.enabled = enabled
            logger.info(f"{'Enabled' if enabled else 'Disabled'} plugin: {plugin_name}")

    def _active(self) -> list[tuple[str, Plugin]]:
        with self._lock:
            return [(name, plugin) for name, plugin in self._plugins.items() if plugin.enabled]

    # ---------- contributions ----------

    def get_all_tools(self) -> list[Callable]:
        """Tools of all enabled plugins; a failing plugin is skipped, not fatal."""
        tools: list[Callable] = []
        for name, plugin in self._active():
            try:
                tools.extend(plugin.get_tools())
            except Exception as e:
                logger.error(f"Plugin '{name}' failed to provide tools: {e}")
        return tools

    def get_plugin_tools(self, reserved: tuple[str, ...] = ()) -> list[PluginTool]:
        """Tools of all enabled plugins as named :class:`PluginTool` objects.

        ``reserved`` are built-in tool names a plugin tool may not take.
        """
        with self._lock:
            contributions: list[tuple[str, Callable]] = []
            for name, plugin in self._active():
                try:
                    contributions.extend((name, func) for func in plugin.get_tools())
                except Exception as e:
                    logger.error(f"Plugin '{name}' failed to provide tools: {e}")
            tools = build_plugin_tools(contributions, reserved)
            return [
                replace(tool, func=partial(self._run_active_tool, tool, self._plugins[tool.plugin]))
                for tool in tools
            ]

    def _run_active_tool(self, tool: PluginTool, owner: Plugin, query: str):
        # Routing may have waited for an LLM since discovery. Check the exact
        # instance and keep shutdown from closing its resources during the call.
        with self._lock:
            if self._plugins.get(tool.plugin) is owner and owner.enabled:
                return tool.func(query)
            return None

    def get_all_commands(self) -> dict[str, Callable]:
        """Commands of all enabled plugins; on a name clash the first plugin wins."""
        commands: dict[str, Callable] = {}
        owners: dict[str, str] = {}
        for name, plugin in self._active():
            try:
                plugin_commands = plugin.get_commands()
                if not isinstance(plugin_commands, dict):
                    raise TypeError("get_commands() must return a dictionary")
            except Exception as e:
                logger.error(f"Plugin '{name}' failed to provide commands: {e}")
                continue
            for command, func in plugin_commands.items():
                if not isinstance(command, str) or not command or any(c.isspace() for c in command) or not callable(func):
                    logger.warning("Ignoring invalid command from plugin %s", name)
                    continue
                command = command.lower()
                if command in commands:
                    logger.warning(
                        f"Command '{command}' of plugin '{name}' ignored: already provided by '{owners[command]}'"
                    )
                    continue
                commands[command] = func
                owners[command] = name
        return commands

    # ---------- introspection ----------

    @staticmethod
    def _safe_metadata(plugin: Plugin) -> dict[str, Any]:
        try:
            return plugin.get_metadata().to_dict()
        except Exception as e:
            logger.error(f"Plugin '{plugin.name}' failed to report metadata: {e}")
            return {"name": plugin.name, "dependencies": []}

    @staticmethod
    def _safe_count(getter: Callable[[], Any]) -> int:
        try:
            return len(getter())
        except Exception:
            return 0

    def get_plugin_info(self, plugin_name: str) -> dict[str, Any] | None:
        plugin = self._plugins.get(plugin_name)
        if plugin is None:
            return None
        info = self._safe_metadata(plugin)
        info.update(
            enabled=plugin.enabled,
            tools_count=self._safe_count(plugin.get_tools),
            commands_count=self._safe_count(plugin.get_commands),
        )
        return info

    def get_all_plugin_info(self) -> dict[str, dict[str, Any]]:
        return {name: info for name in self.get_loaded_plugins() if (info := self.get_plugin_info(name))}


@lazy_singleton
def get_plugin_manager() -> PluginManager:
    """Process-wide plugin manager."""
    return PluginManager()
