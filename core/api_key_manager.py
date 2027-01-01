"""API Key Rotation Manager.

Provides secure API key lifecycle management with support for:
- Multiple active keys per user
- Graceful key rotation without downtime
- Key expiration and auto-revocation
- Key usage tracking
- Audit trail for key operations

Security Features:
- Multiple concurrent active keys (blue-green rotation)
- Key expiration timestamps
- Created/last-used tracking
- Redis-backed storage for distributed deployments
- HMAC-based key hashing for secure storage

Example Usage:
    key_manager = APIKeyManager()

    # Generate new key
    new_key = key_manager.generate_key(user_id="user_123")

    # Validate key
    is_valid, user_id = key_manager.validate_key(api_key="...")

    # Rotate keys
    old_key = "..."
    new_key = key_manager.rotate_key(old_key)
"""
import json
import os
import secrets
from collections.abc import Callable, Iterable, Iterator
from contextlib import contextmanager
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

from filelock import FileLock

from utils.datetime_utils import ensure_aware, utcnow
from utils.logger import Logger
from utils.private_files import open_private_regular, read_private_secret, regular_file_revision, write_private_bytes
from utils.redis_utils import connect_redis, watched_transaction
from utils.secure_hash import hmac_sha256_hex
from utils.singleton import lazy_singleton
from utils.units import BYTES_PER_MB

logger = Logger.get(__name__)
_LAST_USED_INTERVAL = timedelta(minutes=1)
_MAX_KEY_STORE_BYTES = 16 * BYTES_PER_MB
_KEY_STORE_UPDATE_RESERVE = BYTES_PER_MB


def _parse_timestamp(value: str | None) -> datetime | None:
    """Parse a stored ISO timestamp as an aware datetime (None stays None)."""
    return ensure_aware(datetime.fromisoformat(value)) if value else None


def _format_timestamp(value: datetime | None) -> str | None:
    return value.isoformat() if value else None


class APIKey:
    """Represents an API key with metadata."""

    def __init__(
        self,
        key_id: str,
        key_hash: str,
        user_id: str,
        created_at: datetime,
        expires_at: datetime | None = None,
        last_used: datetime | None = None,
        is_active: bool = True,
        metadata: dict[str, Any] | None = None
    ):
        self.key_id = key_id
        self.key_hash = key_hash
        self.user_id = user_id
        self.created_at = created_at
        self.expires_at = expires_at
        self.last_used = last_used
        self.is_active = is_active
        self.metadata = metadata or {}

    def to_dict(self) -> dict[str, Any]:
        """Convert to dictionary for storage."""
        return {
            "key_id": self.key_id,
            "key_hash": self.key_hash,
            "user_id": self.user_id,
            "created_at": _format_timestamp(self.created_at),
            "expires_at": _format_timestamp(self.expires_at),
            "last_used": _format_timestamp(self.last_used),
            "is_active": self.is_active,
            "metadata": self.metadata
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> 'APIKey':
        """Create from dictionary."""
        active = data.get("is_active", True)
        if type(active) is not bool:
            raise ValueError("Invalid API key status")
        return cls(
            key_id=data["key_id"],
            key_hash=data["key_hash"],
            user_id=data["user_id"],
            created_at=_parse_timestamp(data.get("created_at")),
            expires_at=_parse_timestamp(data.get("expires_at")),
            last_used=_parse_timestamp(data.get("last_used")),
            is_active=active,
            metadata=data.get("metadata", {})
        )

    def is_expired(self) -> bool:
        """Check if key is expired."""
        if not self.expires_at:
            return False
        return utcnow() > ensure_aware(self.expires_at)


def _stored_key(data: dict[str, Any], key_hash: str, *, key_id: str | None = None, owner: str | None = None) -> APIKey:
    key = APIKey.from_dict(data)
    if key.key_hash != key_hash or (key_id is not None and key.key_id != key_id) or (
        owner is not None and key.user_id != owner
    ):
        raise ValueError("Inconsistent API key storage indexes")
    return key


class APIKeyManager:
    """Manage API key lifecycle with rotation support."""

    def __init__(
        self,
        redis_url: str | None = None,
        max_keys_per_user: int = 5,
        default_expiry_days: int = 90,
        fallback_to_file: bool = True,
        storage_file: str = "data/api_keys.json"
    ):
        """Initialize API key manager.

        Args:
            redis_url: Redis connection URL
            max_keys_per_user: Maximum active keys per user
            default_expiry_days: Default key expiration in days (0 = no expiry)
            fallback_to_file: Allow local storage before Redis is first selected
            storage_file: File path for fallback storage
        """
        self.max_keys_per_user = max_keys_per_user
        self.default_expiry_days = default_expiry_days
        self.storage_file = Path(storage_file)
        self.storage_file.parent.mkdir(parents=True, exist_ok=True)
        # Key store holds HMAC key hashes + metadata — keep it owner-only.
        try:
            self.storage_file.parent.chmod(0o700)
        except OSError as e:  # unsupported filesystem / Windows
            logger.debug(f"Could not restrict permissions on key store dir: {e}")

        # Secret for key hashing (see _load_or_create_secret for resolution).
        self.secret = self._load_or_create_secret()

        # Serialize first-time migration with local writers. A durable marker
        # also prevents a restart during an outage from accepting stale keys.
        with self._file_lock():
            marker = self._redis_marker
            try:
                with open(marker, "rb", opener=open_private_regular) as file:
                    marker_state = file.read(6)
            except FileNotFoundError:
                marker_state = None
            if marker_state not in (None, b"", b"ready"):
                raise ValueError("Invalid API key Redis migration marker")
            ready = marker_state == b"ready"
            self.redis_client = connect_redis(
                "API Key Manager", redis_url,
                allow_fallback=fallback_to_file and marker_state is None,
                fallback_description="file-based storage",
                verify_connection=not ready,
            )
            if self.redis_client is not None and not ready:
                if marker_state is None:
                    with open(marker, "xb", opener=open_private_regular):
                        pass
                self._migrate_file_keys()
                write_private_bytes(marker, b"ready")

    def _load_or_create_secret(self) -> bytes:
        """Return the HMAC secret used to hash API keys.

        Resolution order:
        1. ``RATE_LIMIT_SECRET`` environment variable (recommended; required to
           keep keys valid across multiple workers / hosts, which each derive the
           same HMAC).
        2. A secret persisted in ``<key-store-dir>/.api_key_secret`` (owner-only),
           created on first run.

        The persisted fallback ensures previously issued keys remain valid across
        process restarts. A per-process random secret (the previous behaviour)
        silently invalidated every stored key on restart.
        """
        env_secret = os.getenv("RATE_LIMIT_SECRET")
        if env_secret:
            return env_secret.encode("utf-8")

        secret_file = self.storage_file.parent / ".api_key_secret"
        with FileLock(f"{secret_file}.lock", mode=0o600):
            try:
                return read_private_secret(secret_file)
            except FileNotFoundError:
                pass

            secret = secrets.token_bytes(32)
            write_private_bytes(secret_file, secret)
            logger.warning("Generated and persisted the API key hashing secret")
            return secret

    def _hash_key(self, api_key: str) -> str:
        """Hash API key for secure storage."""
        return hmac_sha256_hex(api_key, key=self.secret)

    def generate_key(
        self,
        user_id: str,
        expiry_days: int | None = None,
        metadata: dict[str, Any] | None = None
    ) -> tuple[str, str]:
        """Generate a new API key.

        Args:
            user_id: User identifier
            expiry_days: Days until expiration (None = use default, 0 = no expiry)
            metadata: Optional key metadata

        Returns:
            Tuple of (plaintext_key, key_id)
        """
        return self._issue_key(user_id, self._expiry_from_days(expiry_days), metadata)

    def _expiry_from_days(self, expiry_days: int | None) -> datetime | None:
        """Expiry timestamp for *expiry_days* (None = default, 0 = no expiry)."""
        days = self.default_expiry_days if expiry_days is None else expiry_days
        if days < 0:
            # A negative value used to mean "never expires" (only > 0 set a date)
            raise ValueError("expiry_days must be 0 (no expiry) or positive")
        return utcnow() + timedelta(days=days) if days > 0 else None

    def _issue_key(
        self, user_id: str, expires_at: datetime | None, metadata: dict[str, Any] | None,
        *, source_hash: str | None = None,
    ) -> tuple[str, str]:
        # Generate key
        plaintext_key = secrets.token_urlsafe(32)
        key_hash = self._hash_key(plaintext_key)
        key_id = secrets.token_urlsafe(16)

        # Create API key object
        api_key = APIKey(
            key_id=key_id,
            key_hash=key_hash,
            user_id=user_id,
            created_at=utcnow(),
            expires_at=expires_at,
            metadata=metadata or {}
        )

        # Store key
        self._store_key(api_key, source_hash)

        logger.info(f"Generated API key, expires: {expires_at}")

        return plaintext_key, key_id

    def validate_key(self, api_key: str) -> tuple[bool, str | None]:
        """Validate an API key.

        Args:
            api_key: Plaintext API key

        Returns:
            Tuple of (is_valid, user_id)
        """
        stored_key = self._update_key(self._hash_key(api_key), self._record_key_use)
        if stored_key is None or not stored_key.is_active:
            return False, None
        return True, stored_key.user_id

    @staticmethod
    def _record_key_use(key: APIKey) -> APIKey | None:
        if not key.is_active:
            return None
        if key.is_expired():
            key.is_active = False
        else:
            now = utcnow()
            if key.last_used is None or now < key.last_used or now - key.last_used >= _LAST_USED_INTERVAL:
                key.last_used = now
        return key

    def rotate_key(
        self,
        old_key: str,
        expiry_days: int | None = None
    ) -> tuple[str, str]:
        """Rotate an API key (generate new, keep old active temporarily).

        Args:
            old_key: Current API key to rotate
            expiry_days: Days until new key expiration

        Returns:
            Tuple of (new_plaintext_key, new_key_id)
        """
        source = self._update_key(self._hash_key(old_key), self._record_key_use)
        if source is None or not source.is_active:
            raise ValueError("Invalid or expired API key")

        expires_at = self._expiry_from_days(expiry_days)
        if source.expires_at is not None and (expires_at is None or source.expires_at < expires_at):
            expires_at = source.expires_at

        new_key, new_key_id = self._issue_key(
            source.user_id, expires_at, {"rotated_from": source.key_id}, source_hash=source.key_hash
        )
        logger.info("Rotated API key, new key_id: %s", new_key_id)
        return new_key, new_key_id

    def get_key_owner(self, key_id: str) -> str | None:
        """Return the owning user_id for a key id, or None if unknown.

        Used to enforce ownership before revocation so a caller cannot revoke
        another user's key by guessing its id (IDOR).
        """
        stored_key = self._get_key_by_id(key_id)
        return stored_key.user_id if stored_key else None

    def get_issued_key_owner(self, api_key: str) -> str | None:
        """Find the owner of an issued credential, including retired keys.

        For account management only. A matching record grants no access.
        """
        stored_key = self._update_key(self._hash_key(api_key), lambda key: key)
        return stored_key.user_id if stored_key else None

    def revoke_key(self, key_id: str) -> bool:
        """Revoke (deactivate) an API key.

        Args:
            key_id: Key ID to revoke

        Returns:
            True if revoked, False if not found
        """
        stored_key = self._get_key_by_id(key_id)

        if not stored_key:
            return False

        if self._update_key(stored_key.key_hash, self._deactivate_key) is None:
            return False

        logger.info(f"Revoked API key: {key_id}")
        return True

    @staticmethod
    def _deactivate_key(key: APIKey) -> APIKey:
        key.is_active = False
        return key

    def list_keys(
        self,
        user_id: str,
        active_only: bool = False
    ) -> list[dict[str, Any]]:
        """List API keys for a user.

        Args:
            user_id: User identifier
            active_only: Only return active keys

        Returns:
            List of key metadata (no plaintext keys)
        """
        keys = self._get_keys_by_user(user_id)

        # Older records stored the source hash in rotation metadata. Resolve it
        # against all owned keys, including revoked ones, before filtering.
        source_ids = {key.key_hash: key.key_id for key in keys}
        public_ids = set(source_ids.values())
        if active_only:
            keys = [k for k in keys if k.is_active and not k.is_expired()]

        # Convert to display format (hide key hash)
        result = []
        for key in keys:
            metadata = dict(key.metadata)
            if "rotated_from" in metadata:
                source = metadata.pop("rotated_from")
                if isinstance(source, str):
                    if source in source_ids:
                        metadata["rotated_from"] = source_ids[source]
                    elif source in public_ids:
                        metadata["rotated_from"] = source
            result.append({
                "key_id": key.key_id,
                "created_at": _format_timestamp(key.created_at),
                "expires_at": _format_timestamp(key.expires_at),
                "last_used": _format_timestamp(key.last_used),
                "is_active": key.is_active,
                "is_expired": key.is_expired(),
                "metadata": metadata
            })

        return result

    @property
    def _redis_marker(self) -> Path:
        return self.storage_file.with_name(f"{self.storage_file.name}.redis")

    def _file_lock(self) -> FileLock:
        return FileLock(f"{self.storage_file}.lock", timeout=5, mode=0o600)

    @contextmanager
    def _file_keys(self) -> Iterator[dict[str, dict]]:
        with self._file_lock():
            if regular_file_revision(self._redis_marker) is not None:
                raise RuntimeError("API key storage has moved to Redis")
            yield self._load_file_keys()

    def _load_file_keys(self) -> dict[str, dict]:
        try:
            with open(self.storage_file, "rb", opener=open_private_regular) as file:
                raw = file.read(_MAX_KEY_STORE_BYTES + 1)
        except FileNotFoundError:
            return {}
        if len(raw) > _MAX_KEY_STORE_BYTES:
            raise OSError("API key store exceeds its size limit")
        data = json.loads(raw.decode("utf-8"))
        if not isinstance(data, dict):
            raise ValueError("Invalid API key store")
        return data

    def _save_file_keys(self, keys: dict[str, dict], *, issuing: bool = False) -> None:
        body = json.dumps(keys, indent=2, allow_nan=False).encode("utf-8")
        maximum = _MAX_KEY_STORE_BYTES - _KEY_STORE_UPDATE_RESERVE if issuing else _MAX_KEY_STORE_BYTES
        if len(body) > maximum:
            raise OSError("API key store exceeds its size limit")
        write_private_bytes(self.storage_file, body)

    @staticmethod
    def _queue_redis_key(pipe, key: APIKey) -> None:
        pipe.set(f"apikey:hash:{key.key_hash}", json.dumps(key.to_dict()))
        pipe.set(f"apikey:id:{key.key_id}", key.key_hash)
        pipe.sadd(f"apikey:user:{key.user_id}", key.key_id)

    def _check_issuance(self, owner_keys: Iterable[APIKey], source_hash: str | None) -> None:
        active = {key.key_hash for key in owner_keys if key.is_active and not key.is_expired()}
        if source_hash is not None and source_hash not in active:
            raise ValueError("Invalid or expired API key")
        if len(active) >= self.max_keys_per_user:
            raise ValueError(f"User already has maximum of {self.max_keys_per_user} active keys")

    def _store_key(self, key: APIKey, source_hash: str | None) -> None:
        if self.redis_client is not None:
            # Additions change the owner set. Revocations update the source record.
            watched = [f"apikey:user:{key.user_id}"]
            if source_hash is not None:
                watched.append(f"apikey:hash:{source_hash}")

            def issue(pipe) -> None:
                self._check_issuance(self._redis_owner_keys(pipe, key.user_id), source_hash)
                pipe.multi()
                self._queue_redis_key(pipe, key)
                pipe.execute()

            watched_transaction(self.redis_client, watched, issue, "API keys were modified concurrently")
            return

        with self._file_keys() as keys:
            owner_keys = (_stored_key(data, key_hash) for key_hash, data in keys.items() if data["user_id"] == key.user_id)
            self._check_issuance(owner_keys, source_hash)
            keys[key.key_hash] = key.to_dict()
            self._save_file_keys(keys, issuing=True)

    def _migrate_file_keys(self) -> None:
        """Import existing records once, preserving revocations from either store."""
        for key_hash, data in self._load_file_keys().items():
            local_key = _stored_key(data, key_hash)
            redis_key = f"apikey:hash:{local_key.key_hash}"
            redis_id = f"apikey:id:{local_key.key_id}"
            redis_owner = f"apikey:user:{local_key.user_id}"

            def merge(pipe, local_key=local_key, redis_key=redis_key, redis_id=redis_id, redis_owner=redis_owner):
                if pipe.type(redis_owner) not in ("none", "set") or pipe.get(redis_id) not in (None, local_key.key_hash):
                    raise ValueError("Inconsistent API key storage indexes")
                value = pipe.get(redis_key)
                key = _stored_key(
                    json.loads(value), local_key.key_hash, key_id=local_key.key_id, owner=local_key.user_id,
                ) if value is not None else local_key
                key.is_active = key.is_active and local_key.is_active
                if local_key.expires_at is not None and (key.expires_at is None or local_key.expires_at < key.expires_at):
                    key.expires_at = local_key.expires_at
                pipe.multi()
                self._queue_redis_key(pipe, key)
                pipe.execute()

            watched_transaction(self.redis_client, [redis_key, redis_id, redis_owner], merge,
                                "API key changed during migration")

    def _update_key(self, key_hash: str, update: Callable[[APIKey], APIKey | None]) -> APIKey | None:
        """Read and update the current record without overwriting a concurrent revoke."""
        def apply(data: dict[str, Any]) -> tuple[APIKey | None, dict[str, Any] | None]:
            key = _stored_key(data, key_hash)
            before = key.to_dict()
            updated = update(key)
            if updated is None:
                return None, None
            after = updated.to_dict()
            return updated, after if after != before else None

        if self.redis_client is not None:
            redis_key = f"apikey:hash:{key_hash}"

            def transaction(pipe) -> APIKey | None:
                value = pipe.get(redis_key)
                key, updated = apply(json.loads(value)) if value is not None else (None, None)
                if updated is not None:
                    pipe.multi()
                    pipe.set(redis_key, json.dumps(updated))
                    pipe.execute()
                return key

            return watched_transaction(self.redis_client, [redis_key], transaction, "API key was modified concurrently")

        with self._file_keys() as keys:
            data = keys.get(key_hash)
            key, updated = apply(data) if data is not None else (None, None)
            if updated is not None:
                keys[key_hash] = updated
                self._save_file_keys(keys)
            return key

    def _get_key_by_id(self, key_id: str) -> APIKey | None:
        if self.redis_client is not None:
            key_hash = self.redis_client.get(f"apikey:id:{key_id}")
            if key_hash is None:
                return None
            data = self.redis_client.get(f"apikey:hash:{key_hash}")
            return _stored_key(json.loads(data), key_hash, key_id=key_id) if data is not None else None

        with self._file_keys() as keys:
            return next(
                (_stored_key(data, key_hash) for key_hash, data in keys.items() if data["key_id"] == key_id),
                None,
            )

    @staticmethod
    def _redis_owner_keys(client, user_id: str) -> list[APIKey]:
        key_ids = list(client.smembers(f"apikey:user:{user_id}"))
        if not key_ids:
            return []
        hashes = client.mget([f"apikey:id:{key_id}" for key_id in key_ids])
        indexed = [(key_id, key_hash) for key_id, key_hash in zip(key_ids, hashes, strict=True) if key_hash is not None]
        if not indexed:
            return []
        records = client.mget([f"apikey:hash:{key_hash}" for _, key_hash in indexed])
        return [
            _stored_key(json.loads(value), key_hash, key_id=key_id, owner=user_id)
            for (key_id, key_hash), value in zip(indexed, records, strict=True) if value is not None
        ]

    def _get_keys_by_user(self, user_id: str) -> list[APIKey]:
        if self.redis_client is not None:
            return self._redis_owner_keys(self.redis_client, user_id)

        with self._file_keys() as keys:
            return [_stored_key(data, key_hash) for key_hash, data in keys.items() if data["user_id"] == user_id]


@lazy_singleton
def get_api_key_manager() -> APIKeyManager:
    """Get the global API key manager instance."""
    return APIKeyManager()
