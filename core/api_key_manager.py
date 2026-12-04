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
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from datetime import datetime, timedelta
from pathlib import Path
from tempfile import NamedTemporaryFile
from typing import Any

from filelock import FileLock
from redis.exceptions import WatchError

from utils.datetime_utils import ensure_aware, utcnow
from utils.logger import Logger
from utils.redis_utils import connect_redis
from utils.secure_hash import hmac_sha256_hex

logger = Logger.get(__name__)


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
            "created_at": self.created_at.isoformat() if self.created_at else None,
            "expires_at": self.expires_at.isoformat() if self.expires_at else None,
            "last_used": self.last_used.isoformat() if self.last_used else None,
            "is_active": self.is_active,
            "metadata": self.metadata
        }
    
    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> 'APIKey':
        """Create from dictionary."""
        return cls(
            key_id=data["key_id"],
            key_hash=data["key_hash"],
            user_id=data["user_id"],
            created_at=ensure_aware(datetime.fromisoformat(data["created_at"])) if data.get("created_at") else None,
            expires_at=ensure_aware(datetime.fromisoformat(data["expires_at"])) if data.get("expires_at") else None,
            last_used=ensure_aware(datetime.fromisoformat(data["last_used"])) if data.get("last_used") else None,
            is_active=data.get("is_active", True),
            metadata=data.get("metadata", {})
        )
    
    def is_expired(self) -> bool:
        """Check if key is expired."""
        if not self.expires_at:
            return False
        return utcnow() > ensure_aware(self.expires_at)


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
            ready = marker.exists() and marker.read_bytes() == b"ready"
            self.redis_client = connect_redis(
                "API Key Manager", redis_url,
                allow_fallback=fallback_to_file and not marker.exists(),
                fallback_description="file-based storage",
                verify_connection=not ready,
            )
            if self.redis_client is not None and not ready:
                marker.touch(mode=0o600, exist_ok=True)
                self._migrate_file_keys()
                self._write_file(marker, b"ready")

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
        with FileLock(f"{secret_file}.lock"):
            if secret_file.exists():
                secret = secret_file.read_bytes()
                if secret:
                    return secret

            secret = secrets.token_bytes(32)
            self._write_file(secret_file, secret)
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
        # Check key limit
        active_keys = self.list_keys(user_id, active_only=True)
        if len(active_keys) >= self.max_keys_per_user:
            raise ValueError(f"User already has maximum of {self.max_keys_per_user} active keys")
        
        # Generate key
        plaintext_key = secrets.token_urlsafe(32)
        key_hash = self._hash_key(plaintext_key)
        key_id = secrets.token_urlsafe(16)
        
        # Calculate expiry
        expiry_days = expiry_days if expiry_days is not None else self.default_expiry_days
        expires_at = utcnow() + timedelta(days=expiry_days) if expiry_days > 0 else None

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
        self._store_key(api_key)
        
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
            key.last_used = utcnow()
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
        # Validate old key
        is_valid, user_id = self.validate_key(old_key)
        if not is_valid:
            raise ValueError("Invalid or expired API key")
        
        # Generate new key
        new_key, new_key_id = self.generate_key(
            user_id=user_id,
            expiry_days=expiry_days,
            metadata={"rotated_from": self._hash_key(old_key)}
        )
        
        logger.info(f"Rotated API key for user {user_id[:8]}..., new key_id: {new_key_id}")
        
        return new_key, new_key_id
    
    def get_key_owner(self, key_id: str) -> str | None:
        """Return the owning user_id for a key id, or None if unknown.

        Used to enforce ownership before revocation so a caller cannot revoke
        another user's key by guessing its id (IDOR).
        """
        stored_key = self._get_key_by_id(key_id)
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
        
        if active_only:
            keys = [k for k in keys if k.is_active and not k.is_expired()]
        
        # Convert to display format (hide key hash)
        result = []
        for key in keys:
            result.append({
                "key_id": key.key_id,
                "created_at": key.created_at.isoformat() if key.created_at else None,
                "expires_at": key.expires_at.isoformat() if key.expires_at else None,
                "last_used": key.last_used.isoformat() if key.last_used else None,
                "is_active": key.is_active,
                "is_expired": key.is_expired(),
                "metadata": key.metadata
            })
        
        return result
    
    @property
    def _redis_marker(self) -> Path:
        return self.storage_file.with_name(f"{self.storage_file.name}.redis")

    def _file_lock(self) -> FileLock:
        return FileLock(f"{self.storage_file}.lock")

    @contextmanager
    def _file_keys(self) -> Iterator[dict[str, dict]]:
        with self._file_lock():
            if self._redis_marker.exists():
                raise RuntimeError("API key storage has moved to Redis")
            yield self._load_file_keys()

    @staticmethod
    def _write_file(path: Path, content: bytes) -> None:
        """Atomically replace a private file, keeping existing data on failure."""
        temp_path = None
        try:
            with NamedTemporaryFile(dir=path.parent, prefix=f"{path.name}.", suffix=".tmp", delete=False) as output:
                temp_path = Path(output.name)
                output.write(content)
                output.flush()
                os.fsync(output.fileno())
            temp_path.replace(path)
        finally:
            if temp_path is not None:
                temp_path.unlink(missing_ok=True)

    def _load_file_keys(self) -> dict[str, dict]:
        if not self.storage_file.exists():
            return {}
        with self.storage_file.open(encoding="utf-8") as file:
            return json.load(file)

    def _save_file_keys(self, keys: dict[str, dict]) -> None:
        self._write_file(self.storage_file, json.dumps(keys, indent=2).encode("utf-8"))

    @staticmethod
    def _queue_redis_key(pipe, key: APIKey) -> None:
        pipe.set(f"apikey:hash:{key.key_hash}", json.dumps(key.to_dict()))
        pipe.set(f"apikey:id:{key.key_id}", key.key_hash)
        pipe.sadd(f"apikey:user:{key.user_id}", key.key_id)

    def _store_key(self, key: APIKey) -> None:
        if self.redis_client is not None:
            with self.redis_client.pipeline() as pipe:
                self._queue_redis_key(pipe, key)
                pipe.execute()
            return
        with self._file_keys() as keys:
            keys[key.key_hash] = key.to_dict()
            self._save_file_keys(keys)

    def _migrate_file_keys(self) -> None:
        """Import existing records once, preserving revocations from either store."""
        for data in self._load_file_keys().values():
            local_key = APIKey.from_dict(data)
            redis_key = f"apikey:hash:{local_key.key_hash}"

            def merge(pipe, local_key=local_key, redis_key=redis_key):
                value = pipe.get(redis_key)
                key = APIKey.from_dict(json.loads(value)) if value is not None else local_key
                key.is_active = key.is_active and local_key.is_active
                pipe.multi()
                self._queue_redis_key(pipe, key)

            self.redis_client.transaction(merge, redis_key)

    def _update_key(self, key_hash: str, update: Callable[[APIKey], APIKey | None]) -> APIKey | None:
        """Read and update the current record without overwriting a concurrent revoke."""
        if self.redis_client is not None:
            redis_key = f"apikey:hash:{key_hash}"
            for _ in range(5):
                with self.redis_client.pipeline() as pipe:
                    try:
                        pipe.watch(redis_key)
                        value = pipe.get(redis_key)
                        key = update(APIKey.from_dict(json.loads(value))) if value is not None else None
                        if key is not None:
                            pipe.multi()
                            pipe.set(redis_key, json.dumps(key.to_dict()))
                            pipe.execute()
                        return key
                    except WatchError:
                        continue
            raise RuntimeError("API key was modified concurrently")

        with self._file_keys() as keys:
            data = keys.get(key_hash)
            key = update(APIKey.from_dict(data)) if data is not None else None
            if key is not None:
                keys[key_hash] = key.to_dict()
                self._save_file_keys(keys)
            return key

    def _get_key_by_id(self, key_id: str) -> APIKey | None:
        if self.redis_client is not None:
            key_hash = self.redis_client.get(f"apikey:id:{key_id}")
            if key_hash is None:
                return None
            data = self.redis_client.get(f"apikey:hash:{key_hash}")
            return APIKey.from_dict(json.loads(data)) if data is not None else None

        with self._file_keys() as keys:
            return next(
                (APIKey.from_dict(data) for data in keys.values() if data["key_id"] == key_id),
                None,
            )

    def _get_keys_by_user(self, user_id: str) -> list[APIKey]:
        if self.redis_client is not None:
            key_ids = self.redis_client.smembers(f"apikey:user:{user_id}")
            keys = (self._get_key_by_id(key_id) for key_id in key_ids)
            return [key for key in keys if key is not None]

        with self._file_keys() as keys:
            return [APIKey.from_dict(data) for data in keys.values() if data["user_id"] == user_id]


# Global API key manager instance
_api_key_manager: APIKeyManager | None = None


def get_api_key_manager() -> APIKeyManager:
    """Get the global API key manager instance."""
    global _api_key_manager
    if _api_key_manager is None:
        _api_key_manager = APIKeyManager()
    return _api_key_manager
