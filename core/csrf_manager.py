"""CSRF Protection Manager with Redis-backed token storage.

Provides Cross-Site Request Forgery (CSRF) protection for state-changing API operations.
Uses server-side tokens bound to API keys.

Security Features:
- Cryptographically secure token generation (secrets module)
- Short-lived tokens (default 1 hour expiration)
- Per-session token binding
- Redis-backed distributed storage
- Origin and Referer header validation
- Protection for POST/PUT/PATCH/DELETE methods

Example Usage:
    csrf_manager = CSRFManager(redis_url="redis://localhost:6379/0")
    
    # Generate token for client
    token = csrf_manager.generate_token(user_id="user_123")
    
    # Validate token from client
    is_valid = csrf_manager.validate_token(user_id="user_123", token=token)
"""
import secrets
import time
from threading import Lock
from typing import Any
from urllib.parse import urlsplit

from utils.logger import Logger
from utils.redis_utils import SecurityStoreUnavailable, connect_redis

logger = Logger.get(__name__)


class CSRFManager:
    """CSRF token management with Redis storage."""
    
    def __init__(
        self,
        redis_url: str | None = None,
        token_expiry: int = 3600,  # 1 hour default
        max_connections: int = 50,
        fallback_to_memory: bool = True
    ):
        """Initialize CSRF manager.
        
        Args:
            redis_url: Redis connection URL (e.g., redis://localhost:6379/0)
            token_expiry: Token lifetime in seconds (default: 3600 = 1 hour)
            max_connections: Maximum Redis connection pool size
            fallback_to_memory: Allow memory storage when Redis is unavailable at initialization
        """
        self.token_expiry = token_expiry
        self._memory_lock = Lock()
        self.memory_tokens: dict[str, tuple[str, float]] = {}  # {user_id: (token, expiry)}
        
        # Initialize Redis connection (None -> in-memory fallback)
        self.redis_client = connect_redis(
            "CSRF Manager", redis_url, max_connections, allow_fallback=fallback_to_memory
        )
        self.using_redis = self.redis_client is not None

    def generate_token(self, user_id: str) -> str:
        """Generate a 256-bit CSRF token and store it for the given API key."""
        token = secrets.token_urlsafe(32)
        if self.redis_client is not None:
            try:
                self.redis_client.setex(f"csrf:{user_id}", self.token_expiry, token)
            except Exception as error:
                raise SecurityStoreUnavailable("CSRF token storage temporarily unavailable") from error
        else:
            with self._memory_lock:
                self.memory_tokens[user_id] = (token, time.monotonic() + self.token_expiry)
        return token

    def validate_token(self, user_id: str, token: str) -> bool:
        """Check the supplied token against the current unexpired token."""
        if not token or not token.isascii():
            return False

        if self.redis_client is not None:
            try:
                stored_token = self.redis_client.get(f"csrf:{user_id}")
            except Exception as error:
                raise SecurityStoreUnavailable("CSRF token storage temporarily unavailable") from error
            return stored_token is not None and secrets.compare_digest(token, stored_token)

        with self._memory_lock:
            entry = self.memory_tokens.get(user_id)
            if entry is None:
                return False
            stored_token, expiry = entry
            if time.monotonic() >= expiry:
                del self.memory_tokens[user_id]
                return False
            return secrets.compare_digest(token, stored_token)

    def revoke_token(self, user_id: str) -> bool:
        """Revoke the current token and report whether it existed."""
        if self.redis_client is not None:
            try:
                return self.redis_client.delete(f"csrf:{user_id}") > 0
            except Exception as error:
                raise SecurityStoreUnavailable("CSRF token storage temporarily unavailable") from error

        with self._memory_lock:
            return self.memory_tokens.pop(user_id, None) is not None

    def cleanup_expired(self) -> int:
        """Remove expired tokens in memory. Redis enforces its own TTL."""
        now = time.monotonic()
        with self._memory_lock:
            expired = [user_id for user_id, (_, expiry) in self.memory_tokens.items() if expiry <= now]
            for user_id in expired:
                del self.memory_tokens[user_id]
        return len(expired)

    def get_stats(self) -> dict[str, Any]:
        """Get CSRF manager statistics.
        
        Returns:
            Dictionary with token counts and configuration
        """
        stats = {
            "backend": "redis" if self.using_redis else "memory",
            "token_expiry_seconds": self.token_expiry,
            "memory_token_count": len(self.memory_tokens),
        }
        
        if self.redis_client and self.using_redis:
            try:
                # Count CSRF keys in Redis
                stats["redis_token_count"] = sum(1 for _ in self.redis_client.scan_iter("csrf:*"))
            except Exception as e:
                logger.error("CSRF Manager: Failed to get Redis stats (%s)", type(e).__name__)
                stats["redis_error"] = "Failed to query Redis token statistics"
        
        return stats


# Global CSRF manager instance
_csrf_manager: CSRFManager | None = None


def get_csrf_manager() -> CSRFManager:
    """Get the global CSRF manager instance.
    
    Initializes on first call with default configuration.
    """
    global _csrf_manager
    if _csrf_manager is None:
        _csrf_manager = CSRFManager()
    return _csrf_manager


def _http_origin(url: str, *, origin_only: bool) -> tuple[str, str, int] | None:
    if any(ord(char) <= 32 for char in url):
        return None
    try:
        parsed = urlsplit(url)
        if (
            parsed.scheme not in {"http", "https"} or not parsed.hostname
            or parsed.username is not None or parsed.password is not None
            or (origin_only and (parsed.path not in {"", "/"} or parsed.query or parsed.fragment))
        ):
            return None
        port = parsed.port
        if port is None:
            port = 443 if parsed.scheme == "https" else 80
        return parsed.scheme, parsed.hostname, port
    except ValueError:
        return None


def validate_origin_header(origin: str | None, allowed_origins: list[str]) -> bool:
    """Check the Origin header against the configured HTTP origins."""
    normalized = _http_origin(origin, origin_only=True) if origin else None
    return normalized is not None and any(
        normalized == _http_origin(allowed, origin_only=True) for allowed in allowed_origins
    )


def validate_referer_header(referer: str | None, allowed_origins: list[str]) -> bool:
    """Allow a Referer only when its scheme, host and port match a trusted origin."""
    normalized = _http_origin(referer, origin_only=False) if referer else None
    return normalized is not None and any(
        normalized == _http_origin(allowed, origin_only=True) for allowed in allowed_origins
    )
