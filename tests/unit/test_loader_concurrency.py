"""Concurrent initialization, invalidation and shared service lifetimes."""
from concurrent.futures import ThreadPoolExecutor
from functools import partial
from threading import Barrier, Event
from unittest.mock import Mock

import pytest

from core.unified_loader import UnifiedLoader


@pytest.mark.parametrize("kind", ["tools", "resources"])
def test_clear_during_load_cannot_publish_stale_value(kind, monkeypatch):
    entered, release = Event(), Event()
    loader = UnifiedLoader()
    old, new = object(), object()

    def create():
        if entered.is_set():
            return new
        entered.set()
        assert release.wait(4)
        return old

    if kind == "tools":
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


def test_nested_factories_and_recursive_failure_recover():
    loader = UnifiedLoader()
    get = loader.get_resource
    assert get("outer", lambda: get("inner", object)) is get("inner", object)
    with pytest.raises(RuntimeError, match="Circular dependency"):
        get("recursive", lambda: get("recursive", object))
    assert get("recursive", object) is get("recursive", object)


def test_cross_thread_dependency_cycle_is_rejected():
    first_loader, second_loader = UnifiedLoader(), UnifiedLoader()
    barrier = Barrier(2)

    def resource():
        barrier.wait(2)
        return second_loader.get_resource("dependency", dependency)

    def dependency():
        barrier.wait(2)
        return first_loader.get_resource("data", resource)

    with ThreadPoolExecutor(max_workers=2) as pool:
        first = pool.submit(first_loader.get_resource, "data", resource)
        second = pool.submit(second_loader.get_resource, "dependency", dependency)
        for task in (first, second):
            with pytest.raises(RuntimeError, match="Circular dependency"):
                task.result(timeout=3)
    assert first_loader.get_resource("data", lambda: 5) == 5


def test_custom_plugin_directory_is_used_for_discovery(tmp_path):
    (tmp_path / "custom.py").write_text("# discovery only")
    assert UnifiedLoader(plugin_dir=str(tmp_path)).discover_plugins() == ["custom"]
