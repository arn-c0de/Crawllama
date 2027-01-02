"""Redis-based distributed rate limiting with Token Bucket algorithm.

Provides DoS protection through distributed rate limiting across multiple servers.
Implements Token Bucket algorithm for flexible rate limiting with burst support.

Security Features:
- Per-user rate limiting (prevents single user from overwhelming system)
- Per-endpoint rate limiting (different limits for different operations)
- Distributed across multiple API servers (Redis central store)
- Sliding window tracking (accurate rate calculation)
- Connection pooling (efficient Redis connections)
- Automatic key expiration (memory efficient)

Example Configuration:
    REDIS_URL = "redis://localhost:6379/0"
    
    rate_limiter = RedisRateLimiter(redis_url=REDIS_URL)
    
    # Check if request is allowed
    allowed = rate_limiter.check_rate_limit(
        user_id="user_123",
        endpoint="/query",
        limit=10,      # 10 requests
        window=60      # per 60 seconds
    )
"""
import math
import os
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

try:
    import redis
    from redis.connection import ConnectionPool
    REDIS_AVAILABLE = True
except ImportError:
    REDIS_AVAILABLE = False

from utils.logger import Logger
from utils.redis_utils import DEFAULT_REDIS_URL, redact_url_credentials, redis_tls_settings, require_local_redis

logger = Logger.get(__name__)

# Optimistic-transaction attempts before a contended request is denied
_MAX_TRANSACTION_RETRIES = 5

# Fallback buckets are pruned once this many are held in memory
_MAX_MEMORY_BUCKETS = 10000

_DEGRADED_NOTE = "in-memory fallback (Redis unavailable)"


def _bucket_keys(key: str) -> tuple[str, str]:
    """Redis keys holding a bucket's token count and last-update timestamp."""
    return f"{key}:tokens", f"{key}:last_update"


def _seconds_until(target_tokens: float, tokens: float, refill_rate: float) -> float | None:
    """Seconds until the bucket holds ``target_tokens``; None if it never refills."""
    if refill_rate <= 0:
        return None
    return (target_tokens - tokens) / refill_rate


@dataclass
class _BucketState:
    """Token-bucket state threaded through a single rate-limit check."""
    key: str
    user_id: str
    endpoint: str
    limit: int
    window: int
    current_time: float
    tokens: float = 0.0
    refill_rate: float = 0.0


class RedisRateLimiter:
    """Redis-based distributed rate limiter using Token Bucket algorithm."""
    
    def __init__(
        self,
        redis_url: str | None = None,
        redis_client: Any | None = None,
        max_connections: int = 50,
        socket_timeout: int = 5,
        socket_connect_timeout: int = 5,
        retry_on_timeout: bool = True,
        time_source: Callable[[], float] | None = None
    ):
        """
        Initialize Redis rate limiter.

        Args:
            redis_url: Redis connection URL (redis://host:port/db)
            redis_client: Existing Redis client (for testing/injection)
            max_connections: Maximum connections in pool
            socket_timeout: Socket timeout in seconds
            socket_connect_timeout: Connection timeout in seconds
            retry_on_timeout: Retry on timeout
            time_source: Clock used for token-bucket math (defaults to
                time.time). Injectable so tests can use a deterministic clock
                instead of the wall clock, which otherwise makes the
                time-based tests flaky under load.

        Raises:
            ImportError: If redis package not installed
            redis.ConnectionError: If cannot connect to Redis
        """
        if not REDIS_AVAILABLE:
            raise ImportError(
                "Redis package not installed. Install with: pip install redis"
            )

        self._now = time_source or time.time

        # Process-local token buckets used as a fail-CLOSED fallback when Redis
        # is unavailable. This keeps rate limiting active (per-process) instead
        # of disabling it entirely, which would turn a Redis outage into a DoS
        # amplifier. {key: (tokens, last_update)}
        # key -> (tokens, last_update, window)
        self._memory_buckets: dict[str, tuple[float, float, int]] = {}
        self._memory_lock = threading.Lock()

        # Use injected client (for testing) or create new connection
        if redis_client:
            self.redis = redis_client
            self.connection_pool = None
            logger.info("Using injected Redis client")
        else:
            # Get Redis URL from env or parameter
            redis_url = redis_url or os.getenv("REDIS_URL", DEFAULT_REDIS_URL)
            require_local_redis(redis_url)
            
            # Create connection pool for efficiency
            self.connection_pool = ConnectionPool.from_url(
                redis_url,
                max_connections=max_connections,
                socket_timeout=socket_timeout,
                socket_connect_timeout=socket_connect_timeout,
                retry_on_timeout=retry_on_timeout,
                decode_responses=True,
                **redis_tls_settings(redis_url),
            )
            
            # Create Redis client from pool
            self.redis = redis.Redis(connection_pool=self.connection_pool)
            
            # Test connection
            try:
                self.redis.ping()
                logger.info(f"Connected to Redis: {redact_url_credentials(redis_url)}")
            except redis.ConnectionError as e:
                logger.error("Failed to connect to Redis (%s)", type(e).__name__)
                raise
    
    def _get_key(self, user_id: str, endpoint: str) -> str:
        """
        Generate Redis key for rate limiting.
        
        Args:
            user_id: User identifier (API key hash, IP, etc.)
            endpoint: API endpoint path
            
        Returns:
            Redis key string
        """
        # Sanitize inputs to prevent key injection
        user_id_safe = user_id.replace(":", "_").replace(" ", "_")
        endpoint_safe = endpoint.replace(":", "_").replace(" ", "_").replace("/", "_")
        
        return f"ratelimit:{user_id_safe}:{endpoint_safe}"
    
    def check_rate_limit(
        self,
        user_id: str,
        endpoint: str,
        limit: int,
        window: int
    ) -> tuple[bool, dict[str, Any]]:
        """
        Check if request is within rate limit using Token Bucket algorithm.
        
        Token Bucket Algorithm:
        1. Each user has a bucket with `limit` tokens
        2. Tokens refill at rate of `limit/window` per second
        3. Each request consumes 1 token
        4. Request allowed if token available, denied otherwise
        
        Args:
            user_id: User identifier (API key hash, IP, username)
            endpoint: API endpoint path (e.g., "/query", "/search")
            limit: Maximum requests allowed in window
            window: Time window in seconds
            
        Returns:
            Tuple of (allowed, info_dict):
                - allowed: True if request allowed, False if rate limit exceeded
                - info_dict: {
                    "remaining": remaining requests,
                    "reset_at": Unix timestamp when limit resets,
                    "retry_after": seconds to wait before retry
                  }
        """
        key = self._get_key(user_id, endpoint)
        current_time = self._now()
        state = _BucketState(
            key=key, user_id=user_id, endpoint=endpoint,
            limit=limit, window=window, current_time=current_time,
        )

        try:
            return self._check_and_consume(state)

        # SECURITY: fail closed onto a process-local token bucket rather than
        # allowing unconditionally. A Redis outage must not disable rate
        # limiting (which would amplify a DoS).
        except (redis.RedisError, ConnectionError, TimeoutError) as e:
            logger.error(f"Redis error in rate limiting: {e}")
        except Exception:
            # Not an outage but a bug: keep the traceback, and keep limiting.
            logger.exception("Unexpected error in rate limiting")
        return self._check_rate_limit_memory(key, limit, window, current_time)

    def _check_and_consume(self, state: _BucketState) -> tuple[bool, dict[str, Any]]:
        """Read, refill and consume the bucket as one optimistic transaction.

        WATCH/MULTI makes the read-modify-write atomic: if another request
        changes the bucket in between, the transaction aborts and is retried,
        so two concurrent requests can no longer both spend the last token.
        """
        tokens_key, update_key = _bucket_keys(state.key)
        with self.redis.pipeline() as pipe:
            for _ in range(_MAX_TRANSACTION_RETRIES):
                try:
                    pipe.watch(tokens_key, update_key)
                    tokens, last_update = self._parse_bucket_state(
                        pipe.get(tokens_key), pipe.get(update_key), state.limit, state.current_time
                    )
                    state.tokens, state.refill_rate = self._refill_bucket(
                        tokens, last_update, state.current_time, state.limit, state.window
                    )
                    if state.tokens < 1.0:
                        pipe.unwatch()
                        return self._reject_request(state)

                    pipe.multi()
                    pipe.set(tokens_key, state.tokens - 1.0, ex=state.window * 2)
                    pipe.set(update_key, state.current_time, ex=state.window * 2)
                    pipe.execute()
                    return self._allow_request(state)
                except redis.WatchError:
                    continue  # bucket changed concurrently - re-read and retry

        # Persistent contention: deny rather than risk exceeding the limit
        logger.warning(f"Rate limit bucket contention for {state.user_id} on {state.endpoint}")
        return self._reject_request(state)

    @staticmethod
    def _parse_bucket_state(
        tokens_str: str | None, last_update_str: str | None, limit: int, current_time: float
    ) -> tuple[float, float]:
        """Return (tokens, last_update), starting with a full bucket on first use."""
        if tokens_str is None or last_update_str is None:
            return float(limit), current_time
        return float(tokens_str), float(last_update_str)

    @staticmethod
    def _refill_bucket(
        tokens: float, last_update: float, current_time: float, limit: int, window: int
    ) -> tuple[float, float]:
        """Refill tokens based on elapsed time; return (tokens, refill_rate)."""
        # Handle zero/negative limit edge case
        if limit <= 0:
            return 0.0, 0.0

        # Clamped: with several API servers a clock behind the one that wrote
        # last_update gave a negative elapsed time, which REMOVED tokens.
        elapsed = max(0.0, current_time - last_update)
        refill_rate = limit / window  # tokens per second
        # Add tokens (up to limit)
        return min(limit, tokens + elapsed * refill_rate), refill_rate

    @staticmethod
    def _allow_request(state: _BucketState) -> tuple[bool, dict[str, Any]]:
        """Report an allowed request after its token was consumed."""
        tokens = state.tokens - 1.0
        remaining = int(tokens)
        seconds_to_full = _seconds_until(state.limit, tokens, state.refill_rate)
        # A bucket that does not refill is reported like a rejected request's
        reset_at = state.current_time + (state.window if seconds_to_full is None else seconds_to_full)

        logger.debug(
            f"Rate limit OK for {state.user_id} on {state.endpoint}: "
            f"{remaining}/{state.limit} remaining"
        )

        return True, {
            "remaining": remaining,
            "reset_at": int(reset_at),
            "retry_after": 0
        }

    @staticmethod
    def _reject_request(state: _BucketState) -> tuple[bool, dict[str, Any]]:
        """Deny the request and report when the next token becomes available."""
        time_to_next_token = _seconds_until(1.0, state.tokens, state.refill_rate)
        if time_to_next_token is not None:
            reset_at = state.current_time + time_to_next_token
            retry_after = math.ceil(time_to_next_token)
        else:
            # Zero refill rate (limit=0) - never allowed
            reset_at = state.current_time + state.window
            retry_after = state.window

        logger.warning(
            f"Rate limit EXCEEDED for {state.user_id} on {state.endpoint}: "
            f"0/{state.limit} remaining, retry after {retry_after}s"
        )

        return False, {
            "remaining": 0,
            "reset_at": int(reset_at),
            "retry_after": retry_after
        }

    def _check_rate_limit_memory(
        self, key: str, limit: int, window: int, current_time: float
    ) -> tuple[bool, dict[str, Any]]:
        """Process-local token-bucket fallback used when Redis is unavailable."""
        with self._memory_lock:
            self._prune_memory_buckets(current_time)
            tokens, last_update, _ = self._memory_buckets.get(
                key, (float(limit), current_time, window)
            )
            tokens, refill_rate = self._refill_bucket(tokens, last_update, current_time, limit, window)

            if tokens >= 1.0:
                tokens -= 1.0
                self._memory_buckets[key] = (tokens, current_time, window)
                return True, {
                    "remaining": int(tokens),
                    "reset_at": int(current_time + window),
                    "retry_after": 0,
                    "degraded": _DEGRADED_NOTE,
                }

            self._memory_buckets[key] = (tokens, current_time, window)
            time_to_next_token = _seconds_until(1.0, tokens, refill_rate)
            retry_after = window if time_to_next_token is None else math.ceil(time_to_next_token)
            return False, {
                "remaining": 0,
                "reset_at": int(current_time + retry_after),
                "retry_after": retry_after,
                "degraded": _DEGRADED_NOTE,
            }
    
    def _prune_memory_buckets(self, current_time: float, max_entries: int = _MAX_MEMORY_BUCKETS) -> None:
        """Drop fallback buckets that have fully refilled (caller holds the lock).

        A bucket untouched for a whole window is full again, which is the same
        as having no entry, so it can be removed without changing behaviour.
        """
        if len(self._memory_buckets) < max_entries:
            return
        self._memory_buckets = {
            key: bucket for key, bucket in self._memory_buckets.items()
            if current_time - bucket[1] < bucket[2]
        }

    def reset_rate_limit(self, user_id: str, endpoint: str) -> bool:
        """
        Reset rate limit for specific user/endpoint.
        
        Args:
            user_id: User identifier
            endpoint: API endpoint path
            
        Returns:
            True if reset successful, False otherwise
        """
        key = self._get_key(user_id, endpoint)
        
        try:
            pipe = self.redis.pipeline()
            for bucket_key in _bucket_keys(key):
                pipe.delete(bucket_key)
            results = pipe.execute()
            
            deleted = sum(results)
            logger.info(f"Reset rate limit for {user_id} on {endpoint}")
            return deleted > 0
            
        except redis.RedisError as e:
            logger.error(f"Failed to reset rate limit: {e}")
            return False
    
    def get_rate_limit_status(
        self,
        user_id: str,
        endpoint: str,
        limit: int,
        window: int
    ) -> dict[str, Any]:
        """
        Get current rate limit status without consuming a token.
        
        Args:
            user_id: User identifier
            endpoint: API endpoint path
            limit: Maximum requests allowed
            window: Time window in seconds
            
        Returns:
            Status dict with tokens, remaining, reset_at
        """
        key = self._get_key(user_id, endpoint)
        current_time = self._now()
        
        def status(tokens: float, remaining: int, reset_at: int, **extra: Any) -> dict[str, Any]:
            return {
                "tokens": tokens,
                "remaining": remaining,
                "reset_at": reset_at,
                "limit": limit,
                "window": window,
                **extra,
            }

        try:
            pipe = self.redis.pipeline()
            for bucket_key in _bucket_keys(key):
                pipe.get(bucket_key)
            tokens_str, last_update_str = pipe.execute()

            if tokens_str is None:
                # No data - full bucket
                return status(float(limit), limit, int(current_time + window))

            current_tokens, refill_rate = self._refill_bucket(
                float(tokens_str), float(last_update_str), current_time, limit, window
            )
            seconds_to_full = _seconds_until(limit, current_tokens, refill_rate) or 0
            return status(current_tokens, int(current_tokens), int(current_time + seconds_to_full))

        except redis.RedisError as e:
            logger.error(f"Failed to get rate limit status: {e}")
            return status(0, 0, 0, error=str(e))

    def cleanup_expired_keys(self, pattern: str = "ratelimit:*") -> int:
        """
        Cleanup expired rate limit keys (maintenance operation).
        
        Args:
            pattern: Redis key pattern to match
            
        Returns:
            Number of keys deleted
        """
        try:
            deleted = 0
            cursor = 0
            
            while True:
                cursor, keys = self.redis.scan(
                    cursor=cursor,
                    match=pattern,
                    count=100
                )
                
                if keys:
                    # Delete keys in batch
                    deleted += self.redis.delete(*keys)
                
                if cursor == 0:
                    break
            
            logger.info(f"Cleaned up {deleted} expired rate limit keys")
            return deleted
            
        except redis.RedisError as e:
            logger.error(f"Failed to cleanup keys: {e}")
            return 0
    
    def close(self):
        """Close Redis connection and cleanup resources."""
        try:
            if self.connection_pool:
                self.connection_pool.disconnect()
                logger.info("Redis connection pool closed")
        except Exception as e:
            logger.error(f"Error closing Redis connection: {e}")


# Default rate limits per endpoint
DEFAULT_RATE_LIMITS = {
    "/query": {"limit": 10, "window": 60},      # 10 requests per minute
    "/chats/{chat_id}/messages": {"limit": 10, "window": 60},  # a chat message is a query
    "/osint/query": {"limit": 5, "window": 60}, # 5 OSINT queries per minute
    "/osint/company": {"limit": 5, "window": 60}, # 5 company OSINT queries per minute
    "/osint/company/history": {"limit": 5, "window": 60},
    "/osint/company/history/coverage": {"limit": 5, "window": 60},
    "/memory/remember": {"limit": 30, "window": 60},  # 30 memory operations per minute
    "default": {"limit": 60, "window": 60}      # 60 requests per minute default
}


def get_rate_limit_for_endpoint(endpoint: str) -> tuple[int, int]:
    """
    Get rate limit configuration for endpoint.
    
    Args:
        endpoint: API endpoint path
        
    Returns:
        Tuple of (limit, window) in (requests, seconds)
    """
    # Match exact endpoint or use default
    config = DEFAULT_RATE_LIMITS.get(endpoint, DEFAULT_RATE_LIMITS["default"])
    return config["limit"], config["window"]
