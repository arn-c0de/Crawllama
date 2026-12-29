"""Plugin startup and shutdown shared by the API server and the CLI.

Callers pass their own ``get_plugin_manager`` and logger: both entry points
keep their logger name, and the factory is looked up in the calling module
(which is what tests replace).
"""
import logging
from collections.abc import Callable
from typing import Any


def load_enabled_plugins(
    get_manager: Callable[[], Any],
    log: logging.Logger,
    configure: Callable[[Any], None] | None = None,
) -> list[str] | None:
    """Load the plugins enabled in config.json; a broken plugin is never fatal.

    *configure* runs on the manager before loading (e.g. to re-read the config).
    Returns the sorted names of plugins that did not load, or None when plugin
    startup itself failed (already logged).
    """
    try:
        manager = get_manager()
        if configure is not None:
            configure(manager)
        results = manager.load_all_enabled_plugins()
    except Exception as e:
        log.error(f"Plugin startup failed: {e}")
        return None
    return sorted(name for name, loaded in results.items() if not loaded)


def shutdown_plugins(get_manager: Callable[[], Any], log: logging.Logger) -> None:
    """Shut all plugins down; errors are logged, not raised."""
    try:
        get_manager().shutdown_all()
    except Exception as e:
        log.error(f"Error shutting down plugins: {e}")
