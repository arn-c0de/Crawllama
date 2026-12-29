"""Global registry for singleton instances.

This module provides a centralized registry for managing global singleton instances
of various system components like performance trackers, alert systems, loaders, etc.
"""
import logging
import threading
from collections.abc import Callable
from functools import partial
from typing import Any

from utils.pending_loads import PendingLoads

logger = logging.getLogger("crawllama")


class GlobalRegistry:
    """Singleton registry for all global instances."""
    
    _instances: dict[str, Any] = {}
    _factories: dict[str, Callable[[], Any]] = {}
    # Instances whose factory is itself a process-wide singleton: the registry
    # does not keep its own copy, so clearing either side cannot leave the
    # registry and the API holding different instances.
    _delegated: set[str] = set()
    _lock = threading.Lock()
    _loads = PendingLoads(_lock)
    
    @classmethod
    def register_factory(cls, name: str, factory: Callable[[], Any]) -> None:
        """
        Register a factory function for lazy initialization.
        
        Args:
            name: Instance name
            factory: Factory function that creates the instance
        """
        with cls._lock:
            cls._loads.invalidate(name)
            cls._factories[name] = factory
            cls._delegated.discard(name)
            logger.debug(f"Registered factory: {name}")
    
    @classmethod
    def get(cls, name: str, factory: Callable[[], Any] | None = None) -> Any:
        """
        Get or create instance by name.
        
        Args:
            name: Instance name
            factory: Optional factory function if not pre-registered
        
        Returns:
            Instance
            
        Raises:
            ValueError: If no factory registered and none provided
        """
        with cls._lock:
            if name in cls._instances:
                return cls._instances[name]
            create = cls._factories.get(name) if factory is None else factory
            if create is None:
                raise ValueError(f"No factory registered for '{name}'")
            if name in cls._delegated and factory is None:
                load = create
            else:
                def publish(instance):
                    cls._instances[name] = instance

                load = cls._loads.reserve(name, create, publish)
        return load()

    @classmethod
    def set(cls, name: str, instance: Any) -> None:
        """
        Manually set an instance in the registry.
        
        Args:
            name: Instance name
            instance: Instance to store
        """
        with cls._lock:
            cls._loads.invalidate(name)
            cls._instances[name] = instance
            logger.debug(f"Set instance: {name}")
    
    @classmethod
    def clear(cls, name: str | None = None) -> None:
        """
        Clear instance(s) from registry.
        
        Args:
            name: Specific instance name, or None for all
        """
        with cls._lock:
            cls._loads.invalidate(name)
            if name is None:
                cls._instances.clear()
            else:
                cls._instances.pop(name, None)
            delegated = [n for n in cls._delegated if name in (None, n)]
        for key in delegated:
            if key not in _SHARED:
                continue
            current = _accessor(key).take()
            cleanup = _CLEANUP.get(key)
            if current is not None and cleanup:
                try:
                    cleanup(current)
                except Exception as exc:
                    logger.error("Error shutting down %s (%s)", key, type(exc).__name__)

    @classmethod
    def has(cls, name: str) -> bool:
        """Check existence without initializing a component."""
        with cls._lock:
            if name in cls._instances:
                return True
            delegated = name in cls._delegated
        return delegated and name in _SHARED and _accessor(name).peek() is not None

    @classmethod
    def register_delegated(cls, name: str, factory: Callable[[], Any]) -> None:
        """Register a factory that is a singleton itself (see ``_delegated``)."""
        with cls._lock:
            cls._loads.invalidate(name)
            cls._factories[name] = factory
            cls._delegated.add(name)
            cls._instances.pop(name, None)
    
    @classmethod
    def list_instances(cls) -> list:
        """Get list of all registered instance names."""
        with cls._lock:
            names = list(cls._instances)
            delegated = sorted(cls._delegated.difference(names))
        return names + [name for name in delegated if cls.has(name)]

    @classmethod
    def list_factories(cls) -> list[str]:
        with cls._lock:
            return list(cls._factories)


# Resolve accessors lazily so importing the registry starts no components.
_SHARED = {
    "plugin_manager": "core.plugins",
    "unified_loader": "core.unified_loader",
    "performance_tracker": "core.health.integration",
    "alert_system": "core.health.integration",
    "system_monitor": "core.health.integration",
}
_CLEANUP = {
    "plugin_manager": lambda manager: manager.shutdown_all(),
    "system_monitor": lambda monitor: monitor.stop(),
    "unified_loader": lambda loader: loader.clear_cache(),
}


def _accessor(name: str):
    from importlib import import_module

    return getattr(import_module(_SHARED[name]), f"get_{name}")


def _shared_instance(name: str):
    return _accessor(name)()


def _create_safe_fetcher():
    """Factory for SafeFetcher."""
    from utils.safe_fetch import SafeFetcher
    return SafeFetcher()


# Register default factories
for _name in _SHARED:
    GlobalRegistry.register_delegated(_name, partial(_shared_instance, _name))
GlobalRegistry.register_factory("safe_fetcher", _create_safe_fetcher)


# ========== Convenience Functions ==========

def get_unified_loader():
    """Get or create global UnifiedLoader instance."""
    return GlobalRegistry.get("unified_loader")


def get_plugin_manager():
    """Get or create global PluginManager instance."""
    return GlobalRegistry.get("plugin_manager")
