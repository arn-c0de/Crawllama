"""Storage backends of the API-key, RBAC and CSRF managers.

Each manager states its rules once and picks a backend per call: Redis when a
client is configured, otherwise process memory (roles, CSRF tokens) or a
private JSON file (API keys). A backend owns its key names, value formats,
locking and atomicity, so both backends of a pair enforce the same contract.

Redis failures of the role and token stores surface as
``SecurityStoreUnavailable``. The API-key stores let the original error
propagate. No backend ever falls back to another one after a failure.
"""
from __future__ import annotations

import json
import time
from collections.abc import Callable, Iterable, Iterator
from contextlib import contextmanager
from pathlib import Path
from threading import Lock
from typing import TYPE_CHECKING, Any, Protocol

from filelock import FileLock

from utils.datetime_utils import utcnow
from utils.private_files import open_private_regular, regular_file_revision, write_private_bytes
from utils.redis_utils import security_store_errors, watched_transaction

if TYPE_CHECKING:
    from core.api_key_manager import APIKey
    from core.rbac_manager import Role

# Builds a key from a stored record and rejects one that contradicts the hash,
# id or owner it was found under: decode(data, key_hash, *, key_id=None, owner=None)
KeyDecoder = Callable[..., "APIKey"]
# Raises ValueError unless the owner may receive another key: check(owner_keys, source_hash)
IssuanceCheck = Callable[[Iterable["APIKey"], "str | None"], None]
# Maps a stored record to (key to return, record to write or None if unchanged)
RecordUpdate = Callable[[dict[str, Any]], "tuple[APIKey | None, dict[str, Any] | None]"]


class TokenStore(Protocol):
    """One expiring CSRF token per user."""

    def set(self, user_id: str, token: str, ttl: int) -> None: ...

    def get(self, user_id: str) -> str | None: ...

    def delete(self, user_id: str) -> bool: ...


class RoleStore(Protocol):
    """One role per principal."""

    def set(self, principal: str, role: Role, user_info: str | None) -> None: ...

    def get(self, principal: str) -> str | None: ...

    def delete(self, principal: str) -> bool: ...

    def all(self) -> dict[str, str]: ...


class KeyStore(Protocol):
    """API key records by hash, with lookups by key id and by owner."""

    def issue(self, key: APIKey, source_hash: str | None, check: IssuanceCheck) -> None:
        """Add *key* unless *check* rejects the owner's current keys, as one atomic step."""

    def update(self, key_hash: str, apply: RecordUpdate) -> APIKey | None:
        """Apply *apply* to the current record without losing a concurrent change."""

    def get_by_id(self, key_id: str) -> APIKey | None: ...

    def owner_keys(self, user_id: str) -> list[APIKey]: ...


# --- CSRF tokens -----------------------------------------------------------


class RedisTokenStore:
    """Tokens under ``csrf:<user>``; Redis enforces the lifetime."""

    def __init__(self, client: Any, unavailable: str):
        self._client = client
        self._unavailable = unavailable

    def set(self, user_id: str, token: str, ttl: int) -> None:
        with security_store_errors(self._unavailable):
            self._client.set(f"csrf:{user_id}", token, ex=ttl)

    def get(self, user_id: str) -> str | None:
        with security_store_errors(self._unavailable):
            return self._client.get(f"csrf:{user_id}")

    def delete(self, user_id: str) -> bool:
        with security_store_errors(self._unavailable):
            return self._client.delete(f"csrf:{user_id}") > 0

    def count(self) -> int:
        """Number of stored tokens, for statistics. Errors are the caller's to report."""
        return sum(1 for _ in self._client.scan_iter("csrf:*"))


class MemoryTokenStore:
    """Tokens as ``{user: (token, monotonic deadline)}`` in the manager's dict."""

    def __init__(self, tokens: dict[str, tuple[str, float]], lock: Lock):
        self._tokens = tokens
        self._lock = lock

    def set(self, user_id: str, token: str, ttl: int) -> None:
        with self._lock:
            self._tokens[user_id] = (token, time.monotonic() + ttl)

    def get(self, user_id: str) -> str | None:
        with self._lock:
            entry = self._tokens.get(user_id)
            if entry is None:
                return None
            token, deadline = entry
            if time.monotonic() >= deadline:
                del self._tokens[user_id]
                return None
            return token

    def delete(self, user_id: str) -> bool:
        with self._lock:
            return self._tokens.pop(user_id, None) is not None

    def purge_expired(self) -> int:
        now = time.monotonic()
        with self._lock:
            expired = [user_id for user_id, (_, deadline) in self._tokens.items() if deadline <= now]
            for user_id in expired:
                del self._tokens[user_id]
        return len(expired)


# --- Roles -----------------------------------------------------------------


class RedisRoleStore:
    """Roles under ``rbac:role:<principal>`` with audit metadata under ``rbac:meta:<principal>``."""

    _PREFIX = "rbac:role:"

    def __init__(self, client: Any, unavailable: str, batch_size: int):
        self._client = client
        self._unavailable = unavailable
        self._batch_size = batch_size

    def set(self, principal: str, role: Role, user_info: str | None) -> None:
        with security_store_errors(self._unavailable), self._client.pipeline() as transaction:
            transaction.set(f"{self._PREFIX}{principal}", role.value)
            transaction.hset(f"rbac:meta:{principal}", mapping={
                "role": role.value,
                "assigned_at": utcnow().isoformat(),
                "user_info": user_info or "unknown",
            })
            transaction.execute()

    def get(self, principal: str) -> str | None:
        with security_store_errors(self._unavailable):
            return self._client.get(f"{self._PREFIX}{principal}")

    def delete(self, principal: str) -> bool:
        with security_store_errors(self._unavailable):
            return self._client.delete(f"{self._PREFIX}{principal}", f"rbac:meta:{principal}") > 0

    def all(self) -> dict[str, str]:
        with security_store_errors(self._unavailable):
            return self.scan()

    def scan(self) -> dict[str, str]:
        """Read all assignments in batches. Errors are the caller's to report."""
        # SCAN may return a key more than once
        keys = list(dict.fromkeys(self._client.scan_iter(f"{self._PREFIX}*", count=self._batch_size)))
        roles = {}
        for start in range(0, len(keys), self._batch_size):
            batch = keys[start:start + self._batch_size]
            for key, role in zip(batch, self._client.mget(batch), strict=True):
                if role is not None:  # revoked since the scan
                    roles[key.removeprefix(self._PREFIX)] = role
        return roles


class MemoryRoleStore:
    """Roles as ``{principal: Role}`` in the manager's dict."""

    def __init__(self, roles: dict[str, Role], lock: Lock):
        self._roles = roles
        self._lock = lock

    def set(self, principal: str, role: Role, user_info: str | None) -> None:
        with self._lock:
            self._roles[principal] = role

    def get(self, principal: str) -> str | None:
        with self._lock:
            return self._roles.get(principal)

    def delete(self, principal: str) -> bool:
        with self._lock:
            return self._roles.pop(principal, None) is not None

    def all(self) -> dict[str, str]:
        with self._lock:
            roles = self._roles.copy()
        return {principal: role.value for principal, role in roles.items()}


# --- API keys --------------------------------------------------------------


class RedisKeyStore:
    """Records under ``apikey:hash:<hash>``, indexed by ``apikey:id:<id>`` and ``apikey:user:<owner>``.

    Writes run as optimistic transactions, so a concurrent revocation or
    issuance is never overwritten.
    """

    def __init__(self, client: Any, decode: KeyDecoder):
        self._client = client
        self._decode = decode

    @staticmethod
    def _queue(pipe: Any, key: APIKey) -> None:
        pipe.set(f"apikey:hash:{key.key_hash}", json.dumps(key.to_dict()))
        pipe.set(f"apikey:id:{key.key_id}", key.key_hash)
        pipe.sadd(f"apikey:user:{key.user_id}", key.key_id)

    def _owner_keys(self, client: Any, user_id: str) -> list[APIKey]:
        key_ids = list(client.smembers(f"apikey:user:{user_id}"))
        if not key_ids:
            return []
        hashes = client.mget([f"apikey:id:{key_id}" for key_id in key_ids])
        indexed = [(key_id, key_hash) for key_id, key_hash in zip(key_ids, hashes, strict=True) if key_hash is not None]
        if not indexed:
            return []
        records = client.mget([f"apikey:hash:{key_hash}" for _, key_hash in indexed])
        return [
            self._decode(json.loads(value), key_hash, key_id=key_id, owner=user_id)
            for (key_id, key_hash), value in zip(indexed, records, strict=True) if value is not None
        ]

    def issue(self, key: APIKey, source_hash: str | None, check: IssuanceCheck) -> None:
        # Additions change the owner set. Revocations update the source record.
        watched = [f"apikey:user:{key.user_id}"]
        if source_hash is not None:
            watched.append(f"apikey:hash:{source_hash}")

        def attempt(pipe: Any) -> None:
            check(self._owner_keys(pipe, key.user_id), source_hash)
            pipe.multi()
            self._queue(pipe, key)
            pipe.execute()

        watched_transaction(self._client, watched, attempt, "API keys were modified concurrently")

    def update(self, key_hash: str, apply: RecordUpdate) -> APIKey | None:
        redis_key = f"apikey:hash:{key_hash}"

        def attempt(pipe: Any) -> APIKey | None:
            value = pipe.get(redis_key)
            key, updated = apply(json.loads(value)) if value is not None else (None, None)
            if updated is not None:
                pipe.multi()
                pipe.set(redis_key, json.dumps(updated))
                pipe.execute()
            return key

        return watched_transaction(self._client, [redis_key], attempt, "API key was modified concurrently")

    def get_by_id(self, key_id: str) -> APIKey | None:
        key_hash = self._client.get(f"apikey:id:{key_id}")
        if key_hash is None:
            return None
        data = self._client.get(f"apikey:hash:{key_hash}")
        return self._decode(json.loads(data), key_hash, key_id=key_id) if data is not None else None

    def owner_keys(self, user_id: str) -> list[APIKey]:
        return self._owner_keys(self._client, user_id)

    def merge(self, local_key: APIKey) -> None:
        """Import a record from the file store, keeping a revocation or earlier expiry from either side."""
        redis_key = f"apikey:hash:{local_key.key_hash}"
        redis_id = f"apikey:id:{local_key.key_id}"
        redis_owner = f"apikey:user:{local_key.user_id}"

        def attempt(pipe: Any) -> None:
            if pipe.type(redis_owner) not in ("none", "set") or pipe.get(redis_id) not in (None, local_key.key_hash):
                raise ValueError("Inconsistent API key storage indexes")
            value = pipe.get(redis_key)
            key = self._decode(
                json.loads(value), local_key.key_hash, key_id=local_key.key_id, owner=local_key.user_id,
            ) if value is not None else local_key
            key.is_active = key.is_active and local_key.is_active
            if local_key.expires_at is not None and (key.expires_at is None or local_key.expires_at < key.expires_at):
                key.expires_at = local_key.expires_at
            pipe.multi()
            self._queue(pipe, key)
            pipe.execute()

        watched_transaction(self._client, [redis_key, redis_id, redis_owner], attempt,
                            "API key changed during migration")


class FileKeyStore:
    """Records as one private JSON object ``{key_hash: record}``.

    Every operation holds the file lock and rewrites the file atomically. The
    ``<file>.redis`` marker records a migration to Redis; once it exists the
    file is stale and every operation is refused.
    """

    def __init__(self, path: Path, decode: KeyDecoder, max_bytes: int, update_reserve: int):
        self.path = path
        self._decode = decode
        self._max_bytes = max_bytes
        # Issuing stops this far below the limit so that revocations still fit
        self._update_reserve = update_reserve

    @property
    def redis_marker(self) -> Path:
        return self.path.with_name(f"{self.path.name}.redis")

    def lock(self) -> FileLock:
        return FileLock(f"{self.path}.lock", timeout=5, mode=0o600)

    def load(self) -> dict[str, dict]:
        """Read all records. The caller holds the lock."""
        try:
            with open(self.path, "rb", opener=open_private_regular) as file:
                raw = file.read(self._max_bytes + 1)
        except FileNotFoundError:
            return {}
        if len(raw) > self._max_bytes:
            raise OSError("API key store exceeds its size limit")
        data = json.loads(raw.decode("utf-8"))
        if not isinstance(data, dict):
            raise ValueError("Invalid API key store")
        return data

    def _save(self, records: dict[str, dict], *, issuing: bool = False) -> None:
        body = json.dumps(records, indent=2, allow_nan=False).encode("utf-8")
        maximum = self._max_bytes - self._update_reserve if issuing else self._max_bytes
        if len(body) > maximum:
            raise OSError("API key store exceeds its size limit")
        write_private_bytes(self.path, body)

    @contextmanager
    def _records(self) -> Iterator[dict[str, dict]]:
        with self.lock():
            if regular_file_revision(self.redis_marker) is not None:
                raise RuntimeError("API key storage has moved to Redis")
            yield self.load()

    def _owned(self, records: dict[str, dict], user_id: str) -> list[APIKey]:
        return [self._decode(data, key_hash) for key_hash, data in records.items() if data["user_id"] == user_id]

    def issue(self, key: APIKey, source_hash: str | None, check: IssuanceCheck) -> None:
        with self._records() as records:
            check(self._owned(records, key.user_id), source_hash)
            records[key.key_hash] = key.to_dict()
            self._save(records, issuing=True)

    def update(self, key_hash: str, apply: RecordUpdate) -> APIKey | None:
        with self._records() as records:
            data = records.get(key_hash)
            key, updated = apply(data) if data is not None else (None, None)
            if updated is not None:
                records[key_hash] = updated
                self._save(records)
            return key

    def get_by_id(self, key_id: str) -> APIKey | None:
        with self._records() as records:
            return next(
                (self._decode(data, key_hash) for key_hash, data in records.items() if data["key_id"] == key_id),
                None,
            )

    def owner_keys(self, user_id: str) -> list[APIKey]:
        with self._records() as records:
            return self._owned(records, user_id)
