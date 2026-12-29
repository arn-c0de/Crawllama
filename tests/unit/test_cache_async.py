import shutil
import tempfile

import pytest

from core.cache import CacheManager


@pytest.fixture
def temp_cache_dir():
    dirpath = tempfile.mkdtemp()
    yield dirpath
    shutil.rmtree(dirpath)


def test_cache_set_and_get(temp_cache_dir):
    cache = CacheManager(cache_dir=temp_cache_dir, ttl_hours=1)
    key = "test-key"
    value = {"foo": "bar"}
    cache.set(key, value)
    result = cache.get(key)
    assert result == value


def test_cache_expiry(temp_cache_dir):
    import time
    cache = CacheManager(cache_dir=temp_cache_dir, ttl_hours=0.0001)  # ~0.36 seconds
    key = "expire-key"
    value = {"baz": 123}
    cache.set(key, value)
    # Wait for expiry
    time.sleep(0.5)
    result = cache.get(key)
    assert result is None


@pytest.mark.asyncio
async def test_async_cache_set_and_get(temp_cache_dir):
    cache = CacheManager(cache_dir=temp_cache_dir, ttl_hours=1)
    key = "async-key"
    value = {"hello": "world"}
    assert await cache.async_get(key) is None
    await cache.async_set(key, value)
    assert await cache.async_get(key) == value
    # A fresh reader must recover the value from disk, even without aiofiles.
    reader = CacheManager(cache_dir=temp_cache_dir, ttl_hours=1)
    assert await reader.async_get(key) == value


@pytest.mark.asyncio
async def test_sync_and_async_cache_share_disk_format(temp_cache_dir):
    writer = CacheManager(cache_dir=temp_cache_dir)
    reader = CacheManager(cache_dir=temp_cache_dir)
    writer.set("sync", "first")
    assert await reader.async_get("sync") == "first"
    await writer.async_set("async", "second")
    assert reader.get("async") == "second"
