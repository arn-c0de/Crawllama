"""Concurrent initialization, invalidation and shared service lifetimes."""
from concurrent.futures import ThreadPoolExecutor
from functools import partial
from threading import Barrier, Event
from unittest.mock import Mock

import pytest

from core.registry import GlobalRegistry
from core.unified_loader import UnifiedLoader


@pytest.fixture
def registry(monkeypatch):
    monkeypatch.setattr(GlobalRegistry, "_instances", {})
    monkeypatch.setattr(GlobalRegistry, "_factories", GlobalRegistry._factories.copy())
    monkeypatch.setattr(GlobalRegistry, "_delegated", GlobalRegistry._delegated.copy())
    return GlobalRegistry


@pytest.mark.parametrize("kind", ["tools", "resources", "registry"])
def test_clear_during_load_cannot_publish_stale_value(kind, registry, monkeypatch):
    entered, release = Event(), Event()
    loader = UnifiedLoader()
    old, new = object(), object()

    def create():
        if entered.is_set():
            return new
        entered.set()
        assert release.wait(4)
        return old

    if kind == "registry":
        registry.register_factory("slow", create)
        load = partial(registry.get, "slow")
        clear = partial(registry.clear, "slow")
    elif kind == "tools":
        monkeypatch.setattr(loader, "load_class", lambda *_: create)
        load = partial(loader.get_tool, "rag")
        clear = partial(loader.unload_tool, "rag")
    else:
        load = partial(loader.get_resource, "slow", create)
        clear = partial(loader.clear_cache, "resources")

    with ThreadPoolExecutor(max_workers=2) as pool:
        first = pool.submit(load)
        try:
            assert entered.wait(2)
            pool.submit(clear).result(timeout=1)
            assert pool.submit(load).result(timeout=1) is new
        finally:
            release.set()
        assert first.result(timeout=2) is old
        assert load() is new


def test_parallel_tools_construct_only_once(monkeypatch):
    loader = UnifiedLoader()
    entered, release = Event(), Event()
    barrier = Barrier(8)

    def construct():
        entered.set()
        assert release.wait(3)
        return object()

    factory = Mock(side_effect=construct)
    monkeypatch.setattr(loader, "load_class", lambda *_: factory)

    def load():
        barrier.wait(timeout=3)
        return loader.get_tool("rag")

    with ThreadPoolExecutor(max_workers=8) as pool:
        results = [pool.submit(load) for _ in range(8)]
        try:
            assert entered.wait(2)
        finally:
            release.set()
        assert len({id(task.result()) for task in results}) == 1
        factory.assert_called_once()


def test_independent_resources_load_in_parallel():
    loader = UnifiedLoader()
    barrier = Barrier(2)
    with ThreadPoolExecutor(max_workers=2) as pool:
        loads = [pool.submit(loader.get_resource, key, lambda: barrier.wait(2)) for key in ("a", "b")]
        assert sorted(task.result() for task in loads) == [0, 1]


def test_zero_capacity_disables_retention():
    loader = UnifiedLoader()
    loader._max_cached_resources = 0
    assert loader.get_resource("data", object) is not loader.get_resource("data", object)
    assert loader.get_cache_stats()["resources"] == 0


def test_registry_resolves_same_loader_and_clears_it(registry, monkeypatch):
    import core.unified_loader as module
    from utils.singleton import lazy_singleton

    shared = lazy_singleton(UnifiedLoader)
    monkeypatch.setattr(module, "get_unified_loader", shared)
    assert registry.get("unified_loader") is shared()
    registry.clear("unified_loader")
    assert shared.peek() is None


@pytest.mark.parametrize("name", ["system_monitor", "alert_system", "performance_tracker"])
def test_registry_shares_health_components_and_stops_monitor(name, registry, monkeypatch):
    from core.health import integration
    from utils.singleton import lazy_singleton

    shared = lazy_singleton(Mock)
    monkeypatch.setattr(integration, "get_" + name, shared)
    assert not registry.has(name)
    current = shared()
    assert registry.has(name)
    assert registry.get(name) is current
    assert name in registry.list_instances()
    registry.clear(name)
    assert shared.peek() is None
    if name == "system_monitor":
        current.stop.assert_called_once()


def test_registry_cleanup_preserves_replacement(registry, monkeypatch):
    from core import plugins
    from utils.singleton import lazy_singleton

    shared = lazy_singleton(Mock)
    monkeypatch.setattr(plugins, "get_plugin_manager", shared)
    old = shared()
    old.shutdown_all.side_effect = lambda: registry.get("plugin_manager")
    registry.clear("plugin_manager")
    assert shared.peek() is not None
    assert shared.peek() is not old


def test_nested_factories_and_recursive_failure_recover(registry):
    registry.register_factory("inner", object)
    assert registry.get("outer", lambda: registry.get("inner")) is registry.get("inner")
    with pytest.raises(RuntimeError, match="Circular dependency"):
        registry.get("recursive", lambda: registry.get("recursive", object))
    assert not registry.has("recursive")
    assert registry.get("recursive", object) is registry.get("recursive")


def test_cross_thread_dependency_cycle_is_rejected(registry):
    loader = UnifiedLoader()
    barrier = Barrier(2)

    def resource():
        barrier.wait(2)
        return registry.get("dependency")

    def dependency():
        barrier.wait(2)
        return loader.get_resource("data", resource)

    registry.register_factory("dependency", dependency)
    with ThreadPoolExecutor(max_workers=2) as pool:
        first = pool.submit(loader.get_resource, "data", resource)
        second = pool.submit(registry.get, "dependency")
        for task in (first, second):
            with pytest.raises(RuntimeError, match="Circular dependency"):
                task.result(timeout=3)
    assert loader.get_resource("data", lambda: 5) == 5


def test_registry_set_wins_against_older_factory(registry):
    replacement = object()

    def create():
        registry.set("entry", replacement)
        return object()

    assert registry.get("entry", create) is not replacement
    assert registry.get("entry") is replacement


def test_legacy_clear_and_resource_limit_are_scoped(monkeypatch):
    from core import lazy_loader

    shared = UnifiedLoader()
    monkeypatch.setattr(lazy_loader, "get_unified_loader", lambda: shared)
    with pytest.warns(DeprecationWarning):
        modules = lazy_loader.LazyLoader()
        resources = lazy_loader.ResourceManager(max_cached_items=1)
    modules.load_module("math")
    modules.load_module("json")
    modules.clear_cache("math")
    assert list(shared._module_cache) == ["json"]
    assert shared._max_cached_resources == 10
    first = resources.get_resource("first", object)
    resources.get_resource("second", object)
    assert resources.get_resource("first", object) is not first
    assert shared.get_cache_stats()["resources"] == 0


def test_custom_plugin_directory_is_used_for_discovery(tmp_path):
    from core.lazy_loader import PluginLoader

    (tmp_path / "custom.py").write_text("# discovery only")
    with pytest.warns(DeprecationWarning):
        loader = PluginLoader(str(tmp_path))
    assert loader.discover_plugins() == ["custom"]
