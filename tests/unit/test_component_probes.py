"""Health checks avoid modifying application state and stay responsive."""
import asyncio
import json
from threading import get_ident
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from core.cache import CacheManager
from core.health.component_checker import ComponentHealthChecker, HealthStatus


@pytest.mark.asyncio
async def test_cache_probe_preserves_existing_entries_and_counts_only_actual_files(tmp_path):
    directory = tmp_path / "data/cache"
    cache = CacheManager(str(directory))
    cache.set("__health_check__", "existing")
    before = {path.name: path.read_bytes() for path in directory.iterdir()}
    result = await ComponentHealthChecker(tmp_path)._check_cache_system()
    assert result.status == HealthStatus.HEALTHY
    assert result.details["cache_files"] == 1
    assert {path.name: path.read_bytes() for path in directory.iterdir()} == before


@pytest.mark.asyncio
async def test_cache_probe_detects_missing_disk_write(tmp_path, monkeypatch):
    (tmp_path / "data/cache").mkdir(parents=True)
    original = CacheManager.set

    def memory_only(cache, key, value):
        original(cache, key, value)
        cache._entry_path(cache._get_key(key)).unlink(missing_ok=True)

    monkeypatch.setattr(CacheManager, "set", memory_only)
    result = await ComponentHealthChecker(tmp_path)._check_cache_system()
    assert result.status != HealthStatus.HEALTHY


@pytest.mark.asyncio
async def test_missing_storage_is_reported_without_creating_data(tmp_path):
    checker = ComponentHealthChecker(tmp_path)
    assert (await checker._check_cache_system()).status == HealthStatus.DEGRADED
    assert (await checker._check_rag_system()).status == HealthStatus.DEGRADED
    assert not (tmp_path / "data").exists()


@pytest.mark.asyncio
@pytest.mark.parametrize("count", [0, 12, RuntimeError("private index details")])
async def test_index_probe_uses_existing_collection_and_closes_client(tmp_path, monkeypatch, count):
    from tools import rag

    folder = tmp_path / "index"
    folder.mkdir()
    (folder / "chroma.sqlite3").touch()
    (tmp_path / "config.json").write_text(json.dumps({"paths": {"embeddings_dir": "index"}}))
    client = Mock()
    counter = client.get_collection.return_value.count
    if isinstance(count, Exception):
        counter.side_effect = count
    else:
        counter.return_value = count
    factory = Mock(return_value=client)
    monkeypatch.setattr(rag.chromadb, "PersistentClient", factory)
    result = await ComponentHealthChecker(tmp_path)._check_rag_system()
    client.get_collection.assert_called_once()
    client.get_or_create_collection.assert_not_called()
    client.close.assert_called_once()
    assert factory.call_args.kwargs["path"] == str(folder)
    if isinstance(count, Exception):
        assert result.status == HealthStatus.UNHEALTHY
        assert "private" not in result.message
    else:
        assert result.details == {"document_count": count}
        assert result.status == HealthStatus.HEALTHY


@pytest.mark.asyncio
@pytest.mark.parametrize("settings, expected", [
    ({"provider": "openai", "model": "m"}, HealthStatus.HEALTHY),
    ({"provider": "other", "model": "m", "base_url": "url"}, HealthStatus.UNHEALTHY),
    ({"model": " ", "base_url": "url"}, HealthStatus.DEGRADED),
    ({"model": "m", "base_url": []}, HealthStatus.DEGRADED),
    (["model", "base_url"], HealthStatus.UNHEALTHY),
])
async def test_configuration_checks_provider_specific_fields(tmp_path, settings, expected):
    (tmp_path / "config.json").write_text(json.dumps({"llm": settings}))
    assert (await ComponentHealthChecker(tmp_path)._check_config()).status == expected


@pytest.mark.asyncio
async def test_full_scan_reads_one_config_off_loop_and_releases_client(tmp_path, monkeypatch):
    from core import cloud_llm_client

    directory = tmp_path / "custom-cache"
    directory.mkdir()
    CacheManager(str(directory)).set("key", "value")
    config = {"llm": {"model": "test", "base_url": "url"}, "paths": {"cache_dir": "custom-cache"}}
    (tmp_path / "config.json").write_text(json.dumps(config))
    main = get_ident()
    session = Mock()
    reads = []
    load = json.load

    def record(stream, *args, **kwargs):
        if str(getattr(stream, "name", "")).endswith("config.json"):
            reads.append(get_ident())
        return load(stream, *args, **kwargs)

    def create(settings):
        assert get_ident() != main
        assert settings == config["llm"]
        return SimpleNamespace(session=session, model="test")

    monkeypatch.setattr(json, "load", record)
    monkeypatch.setattr(cloud_llm_client, "create_llm_client_from_config", create)
    checker = ComponentHealthChecker(tmp_path)
    results = await checker.check_all_async()
    assert len(reads) == 1 and reads[0] != main
    session.close.assert_called_once()
    assert results["Cache System"].details["cache_files"] == 1
    assert results["LLM Client"].status == HealthStatus.HEALTHY
    results.clear()
    assert len(checker.last_results) == 6


@pytest.mark.asyncio
async def test_overlapping_scans_do_not_republish_older_results(tmp_path, monkeypatch):
    checker = ComponentHealthChecker(tmp_path)
    started, release = asyncio.Event(), asyncio.Event()
    real = checker._check_config

    async def delayed(*args, **kwargs):
        result = await real(*args, **kwargs)
        if not started.is_set():
            started.set()
            await release.wait()
        return result

    monkeypatch.setattr(checker, "_check_config", delayed)
    first = asyncio.create_task(checker.check_all_async())
    try:
        await asyncio.wait_for(started.wait(), 3)
        (tmp_path / "config.json").write_text('{"model":"test","base_url":"url"}')
        second = await checker.check_all_async()
    finally:
        release.set()
    assert (await first)["Configuration"].status == HealthStatus.UNHEALTHY
    assert second["Configuration"].status == HealthStatus.HEALTHY
    assert checker.last_results == second
