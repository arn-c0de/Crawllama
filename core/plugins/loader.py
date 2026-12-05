"""Low-level plugin file handling: discovery, execution and class lookup.

Stateless helpers used by both :class:`core.plugins.PluginManager` (instance
plugins) and :class:`core.unified_loader.UnifiedLoader` (module plugins).
"""
import inspect
import logging
import sys
import types
from pathlib import Path

logger = logging.getLogger("crawllama")

PLUGIN_NAMESPACE = "crawllama_plugins"


def discover_plugins(plugin_dir: Path) -> list[str]:
    """Names of the plugin files (``*.py``, sorted) in ``plugin_dir``."""
    plugin_dir = Path(plugin_dir)
    if not plugin_dir.is_dir():
        logger.warning(f"Plugin directory does not exist: {plugin_dir}")
        return []
    plugins = sorted(
        path.stem for path in plugin_dir.glob("*.py")
        if path.stem.isidentifier() and not path.stem.startswith("_")
    )
    logger.info(f"Discovered {len(plugins)} plugins: {plugins}")
    return plugins


def exec_plugin_source(
    plugin_path: Path,
    source: bytes,
    module_name: str,
    *,
    call_init: bool = True,
) -> types.ModuleType:
    """Execute already-verified ``source`` as a fresh module named ``module_name``.

    The module is registered in ``sys.modules`` while it runs (dataclasses,
    pickling and ``typing.get_type_hints`` look it up there) and stays
    registered on success; on any failure the previous entry is restored.
    """
    module = types.ModuleType(module_name)
    module.__file__ = str(plugin_path)
    previous = sys.modules.get(module_name)
    sys.modules[module_name] = module
    try:
        exec(compile(source, str(plugin_path), "exec"), module.__dict__)  # nosec B102 - sha256-verified plugin
        if call_init and callable(getattr(module, "init_plugin", None)):
            module.init_plugin()
    except BaseException:
        forget_module(module, previous)
        raise
    return module


def forget_module(module: types.ModuleType, previous: types.ModuleType | None = None) -> None:
    """Drop ``module`` from ``sys.modules`` (restoring ``previous`` if given)."""
    name = module.__name__
    if sys.modules.get(name) is module:
        if previous is None:
            del sys.modules[name]
        else:
            sys.modules[name] = previous


def find_plugin_class(plugin_module: types.ModuleType, base_class: type) -> type | None:
    """Return the ``base_class`` subclass defined in ``plugin_module``.

    Classes the module merely imports (other plugins, shared bases) are only
    used if the module defines none itself, so ``from x import OtherPlugin``
    cannot hijack which class gets instantiated.
    """
    candidates = [
        obj for _, obj in inspect.getmembers(plugin_module, inspect.isclass)
        if issubclass(obj, base_class) and obj is not base_class and not inspect.isabstract(obj)
    ]
    own = [cls for cls in candidates if cls.__module__ == plugin_module.__name__]
    chosen = own or candidates
    if len(chosen) > 1:
        logger.warning(
            f"Plugin module {plugin_module.__name__} defines several plugin classes "
            f"{[c.__name__ for c in chosen]}; using {chosen[0].__name__}"
        )
    return chosen[0] if chosen else None
