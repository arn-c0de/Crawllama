"""Disk cache resilience and consistency with the in-memory LRU."""

import json
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from core.cache import CacheManager


@pytest.mark.parametrize("asynchronous", [False, True])
@pytest.mark.parametrize("raw", [b'{"content":"\xff"}', b'{"timestamp":"2020-01-01"}', b"[" * 5000])
async def test_corrupt_disk_entry_is_a_miss(tmp_path, raw, asynchronous):
    cache = CacheManager(str(tmp_path))
    path = cache._entry_path(cache._get_key("key"))
    path.write_bytes(raw)
    value = await cache.async_get("key") if asynchronous else cache.get("key")
    assert value is None
    assert not path.exists()
    assert cache.get_stats()["memory_entries"] == 0


def test_offset_timestamp_survives_disk_and_memory_lookup(tmp_path):
    cache = CacheManager(str(tmp_path), ttl_hours=1)
    path = cache._entry_path(cache._get_key("key"))
    timestamp = datetime.now(timezone(timedelta(hours=-6)))
    path.write_text(json.dumps({"timestamp": timestamp.isoformat(), "content": "ok"}))
    assert cache.get("key") == "ok"
    assert cache.clear_expired() == 0
    assert cache.get("key") == "ok"


def test_clear_expired_evicts_invalid_entries_from_both_tiers(tmp_path):
    cache = CacheManager(str(tmp_path))
    cache.set("key", "stale")
    path = cache._entry_path(cache._get_key("key"))
    path.write_text(json.dumps({"timestamp": datetime.now().isoformat()}))
    assert cache.clear_expired() == 1
    assert cache.get("key") is None


def test_cleanup_failure_does_not_break_lookup(tmp_path, monkeypatch):
    cache = CacheManager(str(tmp_path))
    path = cache._entry_path(cache._get_key("key"))
    path.write_bytes(b"bad")

    def denied(self):
        raise PermissionError

    monkeypatch.setattr(Path, "unlink", denied)
    assert cache.get("key") is None
    assert cache.clear_expired() == 0
