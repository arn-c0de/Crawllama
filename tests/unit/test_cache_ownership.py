"""Cache ownership, quota admission, and coherence across independent clients."""

import json
import os
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest.mock import Mock

import pytest

from core.cache import CacheManager


@pytest.fixture
def cache(tmp_path):
    return CacheManager(str(tmp_path))


def test_maintenance_leaves_unrelated_files_alone(cache, tmp_path):
    paths = [tmp_path / name for name in ("config.json", "f.json", "g" * 64 + ".json", "notes.txt")]
    for path in paths:
        path.write_text("unrelated")
    folder = tmp_path / ("a" * 64 + ".json")
    folder.mkdir()
    cache.set("key", "value")
    assert cache.get_stats()["total_files"] == 1
    assert cache.clear_expired() == 0
    cache.max_size_bytes = 0
    cache._enforce_cache_limit()
    assert cache.clear() == 0
    assert folder.is_dir()
    assert all(path.read_text() == "unrelated" for path in paths)


def test_symlink_is_never_read_touched_or_removed(cache, tmp_path):
    target = tmp_path / "other.json"
    target.write_text('{"content":"other","timestamp":"2099-01-01"}')
    before = target.stat().st_mtime_ns
    link = cache._entry_path(cache._get_key("item"))
    link.symlink_to(target)
    assert cache.get("item") is None
    assert cache.clear_expired() == cache.clear() == 0
    assert link.is_symlink() and target.stat().st_mtime_ns == before


def test_oversized_write_cannot_evict_existing_values(cache):
    cache.set("a", "first")
    cache.set("b", "second")
    cache.max_size_bytes = cache.get_stats()["total_size_bytes"]
    cache.set("a", "🌊" * 100)
    cache.set("huge", "x" * 1000)
    assert cache.get("a") == "first"
    assert cache.get("b") == "second"
    assert cache.get("huge") is None


def test_large_file_rejected_before_open(cache, monkeypatch):
    cache.max_size_bytes = 100
    path = cache._entry_path(cache._get_key("huge"))
    with path.open("wb") as stream:
        stream.truncate(100_000_000)
    monkeypatch.setattr(Path, "open", Mock(side_effect=AssertionError))
    assert cache.get("huge") is None
    assert cache.clear_expired() == 0
    assert path.exists()


def test_memory_hits_are_detached_json_snapshots(cache):
    content = {"items": [{"a": 1}], "tuple": (1, 2)}
    cache.set("key", content)
    content["items"].clear()
    expected = {"items": [{"a": 1}], "tuple": [1, 2]}
    assert cache.get("key") == expected
    cache.get("key")["items"][0]["a"] = 2
    assert cache.get("key") == expected
    cache._mem_cache.clear()
    cache.get("key")["items"].clear()
    assert cache.get("key") == expected


def test_reader_observes_replacement_with_same_size_and_mtime(cache, tmp_path):
    writer = CacheManager(str(tmp_path))
    cache.set("key", "first")
    path = cache._entry_path(cache._get_key("key"))
    timestamp = path.stat().st_mtime_ns
    writer.set("key", "other")
    os.utime(path, ns=(timestamp, timestamp))
    assert cache.get("key") == "other"
    writer.clear()
    assert cache.get("key") is None


def test_other_key_payload_is_not_returned(cache):
    cache.set("a", "private")
    cache._entry_path(cache._get_key("a")).rename(cache._entry_path(cache._get_key("b")))
    assert cache.get("b") is None
    assert cache.get("a") is None


def test_cleanup_skips_replacement_after_validation(cache, monkeypatch):
    path = cache._entry_path(cache._get_key("item"))
    path.write_text("bad")
    original = cache._discard_entry

    def replace_before_delete(target, revision):
        cache.set("item", "new")
        return original(target, revision)

    monkeypatch.setattr(cache, "_discard_entry", replace_before_delete)
    assert cache.clear_expired() == 0
    assert cache.get("item") == "new"


def test_clear_reports_successful_deletions_only(cache, monkeypatch):
    cache.set("keep", "value")
    cache.set("remove", "other")
    keep = cache._entry_path(cache._get_key("keep"))
    unlink = Path.unlink

    def deny_one(path):
        if path == keep:
            raise PermissionError
        unlink(path)

    monkeypatch.setattr(Path, "unlink", deny_one)
    assert cache.clear() == 1
    assert cache.get("keep") == "value"
    assert cache.get("remove") is None


def test_parallel_managers_agree_on_last_committed_snapshot(tmp_path):
    clients = [CacheManager(str(tmp_path)) for _ in range(4)]
    with ThreadPoolExecutor(max_workers=4) as pool:
        list(pool.map(lambda i: clients[i % 4].set("key", [i]), range(32)))
    path = clients[0]._entry_path(clients[0]._get_key("key"))
    committed = json.loads(path.read_bytes())["content"]
    assert all(client.get("key") == committed for client in clients)


def test_hot_page_text_needs_no_json_decoding(cache, monkeypatch):
    page = "ä" * 10000
    cache.set("page", page)
    monkeypatch.setattr("core.cache.json.loads", Mock(side_effect=AssertionError))
    assert cache.get("page") == page
