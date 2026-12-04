"""Verify that storage changes and concurrent use preserve API key revocation."""
import json
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import Event

import fakeredis
import pytest
from redis.exceptions import ConnectionError

from core import api_key_manager
from core.api_key_manager import APIKeyManager


@pytest.fixture
def backend(tmp_path, monkeypatch):
    clients = {"redis": None}

    def connect(*args, allow_fallback, verify_connection, **kwargs):
        if clients["redis"] is None and not allow_fallback:
            raise ConnectionError("Redis unavailable")
        if clients["redis"] is not None and verify_connection:
            clients["redis"].ping()
        return clients["redis"]

    monkeypatch.setenv("RATE_LIMIT_SECRET", "test-storage-secret")
    monkeypatch.setattr(api_key_manager, "connect_redis", connect)
    return clients, tmp_path / "api_keys.json"


def test_migration_preserves_file_keys_and_revocations_from_both_stores(backend):
    clients, path = backend
    local = APIKeyManager(storage_file=path)
    file_only, _ = local.generate_key("owner")
    revoked_in_file, file_id = local.generate_key("owner")
    revoked_in_redis, redis_id = local.generate_key("owner")
    local.revoke_key(file_id)

    records = json.loads(path.read_text())
    server = fakeredis.FakeServer()
    redis = fakeredis.FakeStrictRedis(server=server, decode_responses=True)
    for plaintext, is_active in [(revoked_in_file, True), (revoked_in_redis, False)]:
        key_hash = local._hash_key(plaintext)
        redis.set(f"apikey:hash:{key_hash}", json.dumps({**records[key_hash], "is_active": is_active}))
    clients["redis"] = redis

    manager = APIKeyManager(storage_file=path)
    assert manager.validate_key(file_only) == (True, "owner")
    assert manager.validate_key(revoked_in_file) == (False, None)
    assert manager.validate_key(revoked_in_redis) == (False, None)
    assert manager.get_key_owner(redis_id) == "owner"
    assert len(manager.list_keys("owner", active_only=True)) == 1
    with pytest.raises(RuntimeError, match="moved to Redis"):
        local.validate_key(file_only)

    server.connected = False
    offline = APIKeyManager(storage_file=path)
    with pytest.raises(ConnectionError):
        offline.validate_key(file_only)
    server.connected = True
    assert offline.validate_key(file_only) == (True, "owner")
    assert offline.validate_key(revoked_in_redis) == (False, None)


def test_failed_redis_revocation_does_not_report_success_or_use_stale_file(backend, monkeypatch):
    clients, path = backend
    local = APIKeyManager(storage_file=path)
    plaintext, key_id = local.generate_key("owner")
    clients["redis"] = fakeredis.FakeStrictRedis(decode_responses=True)
    manager = APIKeyManager(storage_file=path)
    original_pipeline = manager.redis_client.pipeline

    def unavailable(*args, **kwargs):
        raise ConnectionError("Redis unavailable")

    monkeypatch.setattr(manager.redis_client, "pipeline", unavailable)
    with pytest.raises(ConnectionError):
        manager.validate_key(plaintext)
    with pytest.raises(ConnectionError):
        manager.revoke_key(key_id)
    monkeypatch.setattr(manager.redis_client, "pipeline", original_pipeline)

    assert manager.revoke_key(key_id)
    reopened = APIKeyManager(storage_file=path)
    assert reopened.validate_key(plaintext) == (False, None)


def test_failed_file_update_preserves_existing_key_records(backend, monkeypatch):
    _, path = backend
    manager = APIKeyManager(storage_file=path)
    _, key_id = manager.generate_key("owner")
    previous = path.read_bytes()
    replace = Path.replace

    def fail_key_write(source, destination):
        if destination == path:
            raise OSError("replacement failed")
        return replace(source, destination)

    monkeypatch.setattr(Path, "replace", fail_key_write)
    with pytest.raises(OSError, match="replacement failed"):
        manager.revoke_key(key_id)
    assert path.read_bytes() == previous


def test_concurrent_use_cannot_undo_redis_key_revocation(backend, monkeypatch):
    clients, path = backend
    # Redis may resolve the fake connection's host during the timed handshake.
    clients["redis"] = fakeredis.FakeStrictRedis(
        server=fakeredis.FakeServer(), host="127.0.0.1", decode_responses=True
    )
    manager = APIKeyManager(storage_file=path)
    plaintext, key_id = manager.generate_key("owner")
    read_key = Event()
    resume = Event()
    record_key_use = manager._record_key_use

    def pause_after_read(key):
        read_key.set()
        assert resume.wait(timeout=5)
        return record_key_use(key)

    monkeypatch.setattr(manager, "_record_key_use", pause_after_read)
    with ThreadPoolExecutor(max_workers=1) as pool:
        validation = pool.submit(manager.validate_key, plaintext)
        try:
            assert read_key.wait(timeout=5)
            assert manager.revoke_key(key_id)
        finally:
            resume.set()
        assert validation.result(timeout=5) == (False, None)

    assert manager.validate_key(plaintext) == (False, None)
    assert manager.list_keys("owner")[0]["is_active"] is False


@pytest.fixture(params=["file", "redis"])
def manager_pair(request, backend):
    clients, path = backend
    if request.param == "redis":
        clients["redis"] = fakeredis.FakeStrictRedis(decode_responses=True)
    return tuple(APIKeyManager(storage_file=path, max_keys_per_user=1) for _ in range(2))


def test_concurrent_issue_respects_owner_limit(manager_pair, monkeypatch):
    first, second = manager_pair
    store = first._store_key

    def issue_competing_key(key, source_hash):
        second.generate_key(key.user_id)
        store(key, source_hash)

    monkeypatch.setattr(first, "_store_key", issue_competing_key)
    with pytest.raises(ValueError, match="maximum"):
        first.generate_key("owner")
    assert len(first.list_keys("owner", active_only=True)) == 1


def test_revoke_before_rotation_commit_prevents_new_key(manager_pair, monkeypatch):
    first, second = manager_pair
    plaintext, key_id = first.generate_key("owner")
    store = first._store_key

    def revoke_then_store(key, source_hash):
        assert second.revoke_key(key_id)
        store(key, source_hash)

    monkeypatch.setattr(first, "_store_key", revoke_then_store)
    with pytest.raises(ValueError, match="Invalid or expired"):
        first.rotate_key(plaintext)
    assert first.list_keys("owner", active_only=True) == []


def test_rotation_lists_public_ids_for_current_and_legacy_records(backend):
    _, path = backend
    manager = APIKeyManager(storage_file=path)
    original, source_id = manager.generate_key("owner")
    rotated, _ = manager.rotate_key(original)
    manager.revoke_key(source_id)
    source_hash = manager._hash_key(original)
    records = json.loads(path.read_text())
    metadata = records[manager._hash_key(rotated)]["metadata"]
    assert metadata["rotated_from"] == source_id
    metadata["rotated_from"] = source_hash
    path.write_text(json.dumps(records))
    listing = manager.list_keys("owner", active_only=True)
    assert listing[0]["metadata"]["rotated_from"] == source_id
    assert source_hash not in json.dumps(listing)
