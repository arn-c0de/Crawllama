"""Verify that storage changes and concurrent use preserve API key revocation."""
import json
import os
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from pathlib import Path
from threading import Event, get_ident
from unittest.mock import Mock

import pytest
from redis.exceptions import ConnectionError as RedisConnectionError

from core import api_key_manager
from core.api_key_manager import APIKeyManager


@pytest.mark.asyncio
async def test_key_issuance_reports_the_committed_key_even_if_audit_fails(monkeypatch, backend):
    from api.models import APIKeyGenerateRequest
    from api.routers import admin

    _, path = backend
    manager = APIKeyManager(storage_file=path)
    caller_thread = get_ident()
    generate = manager.generate_key

    def issue(**kwargs):
        assert get_ident() != caller_thread
        return generate(**kwargs)

    monkeypatch.setattr(manager, "generate_key", issue)
    monkeypatch.setattr(admin, "api_key_manager", manager)
    monkeypatch.setattr(admin, "audit_logger", Mock(log_security_event=Mock(side_effect=OSError("audit unavailable"))))
    result = await admin.generate_api_key(APIKeyGenerateRequest(user_id="owner"), "admin")
    assert manager.validate_key(result["api_key"]) == (True, "owner")


@pytest.mark.parametrize("backend_name", ["file", "redis"])
def test_last_used_is_updated_at_most_once_a_minute(backend, backend_name, fake_redis, monkeypatch):
    clients, path = backend
    clients["redis"] = fake_redis if backend_name == "redis" else None
    manager = APIKeyManager(storage_file=path)
    now = datetime(2026, 1, 1, tzinfo=UTC)
    monkeypatch.setattr(api_key_manager, "utcnow", lambda: now)
    key, key_id = manager.generate_key("owner")
    assert manager.validate_key(key) == (True, "owner")
    first_use = manager.list_keys("owner")[0]["last_used"]
    now += timedelta(seconds=10)
    assert manager.validate_key(key) == (True, "owner")
    assert manager.list_keys("owner")[0]["last_used"] == first_use
    now += timedelta(seconds=50)
    assert manager.validate_key(key) == (True, "owner")
    assert manager.list_keys("owner")[0]["last_used"] == now.isoformat()
    assert manager.revoke_key(key_id)
    assert manager.validate_key(key) == (False, None)


def test_file_budget_leaves_room_for_revocation(backend, monkeypatch):
    _, path = backend
    manager = APIKeyManager(storage_file=path)
    key, key_id = manager.generate_key("owner")
    original = path.read_bytes()
    maximum = len(original) + 400
    monkeypatch.setattr(api_key_manager, "_MAX_KEY_STORE_BYTES", maximum)
    monkeypatch.setattr(api_key_manager, "_KEY_STORE_UPDATE_RESERVE", 400)
    with pytest.raises(OSError, match="size limit"):
        manager.generate_key("owner")
    assert path.read_bytes() == original
    assert manager.revoke_key(key_id)
    assert manager.validate_key(key) == (False, None)
    oversized = path.read_bytes().ljust(maximum + 1, b" ")
    path.write_bytes(oversized)
    with pytest.raises(OSError, match="size limit"):
        manager.validate_key(key)
    assert path.read_bytes() == oversized


def test_redis_secondary_indexes_cannot_expose_or_revoke_another_owners_key(backend, fake_redis):
    clients, path = backend
    clients["redis"] = fake_redis
    manager = APIKeyManager(storage_file=path)
    key, key_id = manager.generate_key("owner")
    fake_redis.sadd("apikey:user:another-owner", key_id)
    with pytest.raises(ValueError, match="Inconsistent"):
        manager.list_keys("another-owner")
    fake_redis.set("apikey:id:unrelated-id", manager._hash_key(key))
    with pytest.raises(ValueError, match="Inconsistent"):
        manager.revoke_key("unrelated-id")
    assert manager.validate_key(key) == (True, "owner")


def test_migration_reports_a_corrupt_index_before_writing_a_key(backend, fake_redis):
    clients, path = backend
    local = APIKeyManager(storage_file=path)
    key, key_id = local.generate_key("owner")
    clients["redis"] = fake_redis
    fake_redis.set("apikey:user:owner", "invalid index")

    with pytest.raises(ValueError, match="Inconsistent"):
        APIKeyManager(storage_file=path)
    assert not fake_redis.exists(f"apikey:hash:{local._hash_key(key)}", f"apikey:id:{key_id}")

    fake_redis.delete("apikey:user:owner")
    migrated = APIKeyManager(storage_file=path)
    assert migrated.validate_key(key) == (True, "owner")


@pytest.mark.parametrize("earlier_store", ["file", "redis"])
def test_migration_uses_the_earliest_expiration(backend, fake_redis, monkeypatch, earlier_store):
    clients, path = backend
    now = datetime(2026, 1, 1, tzinfo=UTC)
    monkeypatch.setattr(api_key_manager, "utcnow", lambda: now)
    local = APIKeyManager(storage_file=path)
    key, _ = local.generate_key("owner", expiry_days=0)
    key_hash = local._hash_key(key)
    data = json.loads(path.read_text())
    expired = (now - timedelta(days=1)).isoformat()
    if earlier_store == "file":
        fake_redis.set(f"apikey:hash:{key_hash}", json.dumps(data[key_hash]))
        data[key_hash]["expires_at"] = expired
        path.write_text(json.dumps(data))
    else:
        fake_redis.set(f"apikey:hash:{key_hash}", json.dumps({**data[key_hash], "expires_at": expired}))

    clients["redis"] = fake_redis
    manager = APIKeyManager(storage_file=path)
    assert manager.validate_key(key) == (False, None)
    assert manager.list_keys("owner")[0]["expires_at"] == expired


@pytest.fixture
def backend(tmp_path, monkeypatch):
    clients = {"redis": None}

    def connect(*args, allow_fallback, verify_connection, **kwargs):
        if clients["redis"] is None and not allow_fallback:
            raise RedisConnectionError("Redis unavailable")
        if clients["redis"] is not None and verify_connection:
            clients["redis"].ping()
        return clients["redis"]

    monkeypatch.setenv("RATE_LIMIT_SECRET", "test-storage-secret")
    monkeypatch.setattr(api_key_manager, "connect_redis", connect)
    return clients, tmp_path / "api_keys.json"


def test_migration_preserves_file_keys_and_revocations_from_both_stores(backend, fake_redis_server, fake_redis):
    clients, path = backend
    local = APIKeyManager(storage_file=path)
    file_only, _ = local.generate_key("owner")
    revoked_in_file, file_id = local.generate_key("owner")
    revoked_in_redis, redis_id = local.generate_key("owner")
    local.revoke_key(file_id)

    records = json.loads(path.read_text())
    server, redis = fake_redis_server, fake_redis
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
    with pytest.raises(RedisConnectionError):
        offline.validate_key(file_only)
    server.connected = True
    assert offline.validate_key(file_only) == (True, "owner")
    assert offline.validate_key(revoked_in_redis) == (False, None)


def test_failed_redis_revocation_does_not_report_success_or_use_stale_file(backend, monkeypatch, fake_redis):
    clients, path = backend
    local = APIKeyManager(storage_file=path)
    plaintext, key_id = local.generate_key("owner")
    clients["redis"] = fake_redis
    manager = APIKeyManager(storage_file=path)
    original_pipeline = manager.redis_client.pipeline

    def unavailable(*args, **kwargs):
        raise RedisConnectionError("Redis unavailable")

    monkeypatch.setattr(manager.redis_client, "pipeline", unavailable)
    with pytest.raises(RedisConnectionError):
        manager.validate_key(plaintext)
    with pytest.raises(RedisConnectionError):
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
    replace = os.replace

    def fail_key_write(source, destination):
        if Path(destination) == path:
            raise OSError("replacement failed")
        return replace(source, destination)

    monkeypatch.setattr(os, "replace", fail_key_write)
    with pytest.raises(OSError, match="replacement failed"):
        manager.revoke_key(key_id)
    assert path.read_bytes() == previous


@pytest.mark.skipif(os.name == "nt", reason="POSIX symlinks")
def test_key_store_rejects_linked_secrets_and_redis_marker(backend, monkeypatch):
    _, path = backend
    unrelated = path.parent / "unrelated"
    unrelated.write_bytes(b"fixture")
    marker = path.with_suffix(".json.redis")
    marker.symlink_to(unrelated)
    with pytest.raises(OSError):
        APIKeyManager(storage_file=path)

    marker.unlink()
    monkeypatch.delenv("RATE_LIMIT_SECRET")
    secret = path.parent / ".api_key_secret"
    secret.symlink_to(unrelated)
    with pytest.raises(OSError):
        APIKeyManager(storage_file=path)
    assert unrelated.read_bytes() == b"fixture"


def test_empty_persisted_secret_is_not_silently_replaced(backend, monkeypatch):
    _, path = backend
    monkeypatch.delenv("RATE_LIMIT_SECRET")
    secret = path.parent / ".api_key_secret"
    secret.touch()
    with pytest.raises(ValueError, match="secret file size"):
        APIKeyManager(storage_file=path)
    assert secret.read_bytes() == b""


def test_concurrent_use_cannot_undo_redis_key_revocation(backend, monkeypatch, fake_redis):
    clients, path = backend
    clients["redis"] = fake_redis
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
def manager_pair(request, backend, fake_redis):
    clients, path = backend
    if request.param == "redis":
        clients["redis"] = fake_redis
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
