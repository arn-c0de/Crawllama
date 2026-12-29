import asyncio
from threading import get_ident

import pytest

from core.cache import CacheManager


def test_cache_set_and_get(tmp_path):
    cache = CacheManager(cache_dir=str(tmp_path), ttl_hours=1)
    key = "test-key"
    value = {"foo": "bar"}
    cache.set(key, value)
    result = cache.get(key)
    assert result == value


def test_cache_expiry(tmp_path):
    cache = CacheManager(cache_dir=str(tmp_path), ttl_hours=-1)
    key = "expire-key"
    value = {"baz": 123}
    cache.set(key, value)
    result = cache.get(key)
    assert result is None


@pytest.mark.asyncio
async def test_async_cache_set_and_get(tmp_path):
    cache = CacheManager(cache_dir=str(tmp_path), ttl_hours=1)
    key = "async-key"
    value = {"hello": "world"}
    assert await cache.async_get(key) is None
    await cache.async_set(key, value)
    assert await cache.async_get(key) == value
    # A fresh reader must recover the value from disk, even without aiofiles.
    reader = CacheManager(cache_dir=str(tmp_path), ttl_hours=1)
    assert await reader.async_get(key) == value


@pytest.mark.asyncio
async def test_sync_and_async_cache_share_disk_format(tmp_path):
    writer = CacheManager(cache_dir=str(tmp_path))
    reader = CacheManager(cache_dir=str(tmp_path))
    writer.set("sync", "first")
    assert await reader.async_get("sync") == "first"
    await writer.async_set("async", "second")
    assert reader.get("async") == "second"


@pytest.mark.asyncio
async def test_async_cache_keeps_filesystem_work_off_event_loop(tmp_path, monkeypatch):
    cache = CacheManager(str(tmp_path))
    loop_thread = get_ident()
    calls = []

    def track(method_name):
        original = getattr(cache, method_name)

        def checked(*args, **kwargs):
            calls.append(method_name)
            assert get_ident() != loop_thread
            return original(*args, **kwargs)

        monkeypatch.setattr(cache, method_name, checked)

    for method in ("_write_payload", "_entry_files", "_touch", "_read_entry"):
        track(method)

    await cache.async_set("key", "value")
    assert await cache.async_get("key") == "value"
    cache._mem_cache.clear()
    assert await cache.async_get("key") == "value"
    assert calls == ["_write_payload", "_entry_files", "_touch", "_read_entry", "_touch"]


@pytest.mark.asyncio
async def test_concurrent_writes_leave_memory_and_disk_in_sync(tmp_path):
    cache = CacheManager(str(tmp_path))
    await asyncio.gather(*(cache.async_set("shared", i) for i in range(24)))

    latest = cache.get("shared")
    assert latest in range(24)
    assert CacheManager(str(tmp_path)).get("shared") == latest


@pytest.mark.asyncio
async def test_async_set_finishes_eviction_before_returning(tmp_path):
    cache = CacheManager(str(tmp_path), max_size_mb=0)
    await cache.async_set("key", "value")
    stats = cache.get_stats()
    assert stats["memory_entries"] == stats["total_files"] == stats["total_size_bytes"] == 0
