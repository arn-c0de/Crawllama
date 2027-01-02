"""Both backends of each security store keep the same contract and their own storage format."""
import json
import os
from datetime import UTC, datetime, timedelta
from stat import S_IMODE
from threading import Lock

import pytest

from core import security_storage
from core.api_key_manager import APIKey, _stored_key
from core.rbac_manager import Role
from core.security_storage import (
    FileKeyStore,
    MemoryRoleStore,
    MemoryTokenStore,
    RedisKeyStore,
    RedisRoleStore,
    RedisTokenStore,
)
from utils.redis_utils import SecurityStoreUnavailable


def _api_key(name: str, owner: str = "owner", **fields) -> APIKey:
    return APIKey(f"id-{name}", f"hash-{name}", owner, datetime(2026, 1, 1, tzinfo=UTC), **fields)


def _allow(owner_keys, source_hash):
    list(owner_keys)


@pytest.fixture(params=["memory", "redis"])
def token_store(request, fake_redis):
    if request.param == "redis":
        return RedisTokenStore(fake_redis, "tokens down")
    return MemoryTokenStore({}, Lock())


@pytest.fixture(params=["memory", "redis"])
def role_store(request, fake_redis):
    if request.param == "redis":
        return RedisRoleStore(fake_redis, "roles down", batch_size=2)
    return MemoryRoleStore({}, Lock())


@pytest.fixture(params=["file", "redis"])
def key_store(request, fake_redis, tmp_path):
    if request.param == "redis":
        return RedisKeyStore(fake_redis, _stored_key)
    return FileKeyStore(tmp_path / "api_keys.json", _stored_key, max_bytes=100_000, update_reserve=1_000)


def test_token_stores_keep_one_token_per_user(token_store):
    assert token_store.get("alice") is None
    assert not token_store.delete("alice")

    token_store.set("alice", "first", 60)
    token_store.set("alice", "second", 60)
    token_store.set("bob", "other", 60)

    assert token_store.get("alice") == "second"
    assert token_store.delete("alice")
    assert token_store.get("alice") is None
    assert token_store.get("bob") == "other"


def test_redis_tokens_expire_in_redis(fake_redis):
    store = RedisTokenStore(fake_redis, "tokens down")
    store.set("alice", "token", 90)

    assert fake_redis.get("csrf:alice") == "token"
    assert 0 < fake_redis.ttl("csrf:alice") <= 90
    assert store.count() == 1


def test_memory_tokens_expire_at_their_deadline(monkeypatch):
    now = 1000.0
    monkeypatch.setattr(security_storage.time, "monotonic", lambda: now)
    tokens = {}
    store = MemoryTokenStore(tokens, Lock())
    store.set("short", "a", 10)
    store.set("long", "b", 100)
    store.set("unread", "c", 10)
    assert tokens["short"] == ("a", 1010.0)

    now = 1010.0
    assert store.get("short") is None
    assert "short" not in tokens  # an expired token is dropped when read
    assert store.get("long") == "b"
    assert store.purge_expired() == 1
    assert set(tokens) == {"long"}


def test_role_stores_keep_one_role_per_principal(role_store):
    assert role_store.get("alice") is None
    assert not role_store.delete("alice")
    assert role_store.all() == {}

    role_store.set("alice", Role.USER, None)
    role_store.set("alice", Role.ADMIN, "promoted")
    for principal in ("bob", "carol:x"):
        role_store.set(principal, Role.READ_ONLY, None)

    assert role_store.get("alice") == "admin"
    assert role_store.all() == {"alice": "admin", "bob": "read_only", "carol:x": "read_only"}
    assert role_store.delete("alice")
    assert role_store.get("alice") is None
    assert role_store.all() == {"bob": "read_only", "carol:x": "read_only"}


def test_redis_roles_carry_audit_metadata_that_is_removed_with_the_role(fake_redis):
    store = RedisRoleStore(fake_redis, "roles down", batch_size=500)
    store.set("alice", Role.USER, None)

    assert fake_redis.get("rbac:role:alice") == "user"
    meta = fake_redis.hgetall("rbac:meta:alice")
    assert meta["role"] == "user" and meta["user_info"] == "unknown"
    assert datetime.fromisoformat(meta["assigned_at"]).tzinfo is not None

    assert store.delete("alice")
    assert not fake_redis.exists("rbac:role:alice", "rbac:meta:alice")


def test_memory_roles_stay_role_objects_in_the_shared_dict():
    roles = {}
    MemoryRoleStore(roles, Lock()).set("alice", Role.ADMIN, "ignored")
    assert roles == {"alice": Role.ADMIN} and type(roles["alice"]) is Role


def test_redis_role_and_token_failures_are_reported_as_unavailable(fake_redis_server, fake_redis):
    roles = RedisRoleStore(fake_redis, "roles down", batch_size=500)
    tokens = RedisTokenStore(fake_redis, "tokens down")
    fake_redis_server.connected = False

    for action in (
        lambda: roles.set("alice", Role.ADMIN, None), lambda: roles.get("alice"),
        lambda: roles.delete("alice"), roles.all,
    ):
        with pytest.raises(SecurityStoreUnavailable, match="roles down"):
            action()
    for action in (lambda: tokens.set("alice", "t", 60), lambda: tokens.get("alice"), lambda: tokens.delete("alice")):
        with pytest.raises(SecurityStoreUnavailable, match="tokens down"):
            action()


def test_key_stores_find_keys_by_id_and_owner(key_store):
    first, second, foreign = _api_key("a"), _api_key("b"), _api_key("c", owner="other")
    for key in (first, second, foreign):
        key_store.issue(key, None, _allow)

    assert key_store.get_by_id("id-b").to_dict() == second.to_dict()
    assert key_store.get_by_id("missing") is None
    assert sorted(key.key_id for key in key_store.owner_keys("owner")) == ["id-a", "id-b"]
    assert key_store.owner_keys("nobody") == []


def test_key_stores_show_the_check_the_owners_keys_and_store_nothing_when_it_rejects(key_store):
    key_store.issue(_api_key("a"), None, _allow)
    key_store.issue(_api_key("c", owner="other"), None, _allow)
    seen = []

    def reject(owner_keys, source_hash):
        seen.append(([key.key_id for key in owner_keys], source_hash))
        raise ValueError("limit reached")

    with pytest.raises(ValueError, match="limit reached"):
        key_store.issue(_api_key("b"), "hash-a", reject)
    assert seen == [(["id-a"], "hash-a")]
    assert key_store.get_by_id("id-b") is None
    assert len(key_store.owner_keys("owner")) == 1


def test_key_stores_write_only_changed_records(key_store):
    key = _api_key("a")
    key_store.issue(key, None, _allow)
    revoked = {**key.to_dict(), "is_active": False}
    calls = []

    def revoke(data):
        calls.append(data)
        return _stored_key(revoked, "hash-a"), revoked

    assert key_store.update("missing", revoke) is None
    assert calls == []
    assert key_store.update("hash-a", lambda data: (_stored_key(data, "hash-a"), None)).is_active
    assert key_store.get_by_id("id-a").is_active
    assert not key_store.update("hash-a", revoke).is_active
    assert calls == [key.to_dict()]
    assert not key_store.get_by_id("id-a").is_active
    assert key_store.update("hash-a", lambda data: (None, None)) is None


def test_file_key_store_keeps_a_private_json_object_and_stops_at_the_redis_marker(tmp_path):
    path = tmp_path / "api_keys.json"
    store = FileKeyStore(path, _stored_key, max_bytes=100_000, update_reserve=1_000)
    key = _api_key("a")
    store.issue(key, None, _allow)

    assert json.loads(path.read_text()) == {"hash-a": key.to_dict()}
    if os.name == "posix":
        assert S_IMODE(path.stat().st_mode) == 0o600
    assert store.redis_marker == tmp_path / "api_keys.json.redis"

    store.redis_marker.write_bytes(b"ready")
    for action in (
        lambda: store.issue(_api_key("b"), None, _allow), lambda: store.update("hash-a", lambda data: (None, None)),
        lambda: store.get_by_id("id-a"), lambda: store.owner_keys("owner"),
    ):
        with pytest.raises(RuntimeError, match="moved to Redis"):
            action()
    assert json.loads(path.read_text()) == {"hash-a": key.to_dict()}


def test_file_key_store_reserves_room_for_updates(tmp_path):
    path = tmp_path / "api_keys.json"
    FileKeyStore(path, _stored_key, max_bytes=100_000, update_reserve=0).issue(_api_key("a"), None, _allow)
    size = len(path.read_bytes())
    full = FileKeyStore(path, _stored_key, max_bytes=size + 50, update_reserve=50)

    with pytest.raises(OSError, match="size limit"):
        full.issue(_api_key("b"), None, _allow)
    revoked = {**_api_key("a").to_dict(), "is_active": False}
    assert not full.update("hash-a", lambda data: (_stored_key(revoked, "hash-a"), revoked)).is_active

    with pytest.raises(OSError, match="size limit"):
        FileKeyStore(path, _stored_key, max_bytes=size - 1, update_reserve=0).owner_keys("owner")


def test_redis_key_store_indexes_each_record_and_rejects_a_contradicting_index(fake_redis):
    store = RedisKeyStore(fake_redis, _stored_key)
    key = _api_key("a")
    store.issue(key, None, _allow)

    assert json.loads(fake_redis.get("apikey:hash:hash-a")) == key.to_dict()
    assert fake_redis.get("apikey:id:id-a") == "hash-a"
    assert fake_redis.smembers("apikey:user:owner") == {"id-a"}

    fake_redis.sadd("apikey:user:other", "id-a")
    fake_redis.set("apikey:id:alias", "hash-a")
    with pytest.raises(ValueError, match="Inconsistent"):
        store.owner_keys("other")
    with pytest.raises(ValueError, match="Inconsistent"):
        store.get_by_id("alias")


def test_redis_key_store_retries_an_issue_that_raced_with_another(fake_redis):
    store = RedisKeyStore(fake_redis, _stored_key)
    seen = []

    def check(owner_keys, source_hash):
        seen.append(len(owner_keys))
        if len(seen) == 1:
            store.issue(_api_key("rival"), None, _allow)  # another client wins the race

    store.issue(_api_key("a"), None, check)
    assert seen == [0, 1]
    assert len(store.owner_keys("owner")) == 2


def test_redis_merge_keeps_the_revocation_and_earliest_expiry_of_either_side(fake_redis):
    store = RedisKeyStore(fake_redis, _stored_key)
    soon = datetime(2026, 2, 1, tzinfo=UTC)
    store.issue(_api_key("a", is_active=False, expires_at=soon + timedelta(days=30)), None, _allow)

    store.merge(_api_key("a", expires_at=soon))
    store.merge(_api_key("b", is_active=False))

    merged = store.get_by_id("id-a")
    assert not merged.is_active and merged.expires_at == soon
    assert not store.get_by_id("id-b").is_active
    assert fake_redis.smembers("apikey:user:owner") == {"id-a", "id-b"}

    fake_redis.set("apikey:id:id-c", "another-hash")
    with pytest.raises(ValueError, match="Inconsistent"):
        store.merge(_api_key("c"))
    assert not fake_redis.exists("apikey:hash:hash-c")
