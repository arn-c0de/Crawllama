"""Shared Redis connection setup for the security managers.

The API-key, RBAC and CSRF managers use pooled, decoding Redis clients.
Callers can verify connectivity at startup and select a fallback.
"""
from __future__ import annotations

import os
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from typing import Any, TypeVar
from urllib.parse import urlsplit, urlunsplit

try:
    import redis
    from redis.connection import ConnectionPool
    REDIS_AVAILABLE = True
except ImportError:
    REDIS_AVAILABLE = False

from utils.logger import Logger

logger = Logger.get(__name__)

DEFAULT_REDIS_URL = "redis://localhost:6379/0"

# Attempts of an optimistic transaction before reporting a conflict
_WATCH_ATTEMPTS = 5

T = TypeVar("T")


class SecurityStoreUnavailable(RuntimeError):
    """A configured Redis security store could not complete an operation."""


@contextmanager
def security_store_errors(message: str) -> Iterator[None]:
    """Report any failure of a Redis security store as SecurityStoreUnavailable(*message*)."""
    try:
        yield
    except Exception as error:
        raise SecurityStoreUnavailable(message) from error


def watched_transaction(client: Any, keys: list[str], attempt: Callable[[Any], T], conflict: str) -> T:
    """Run *attempt* with a pipeline watching *keys*; retry when another client changes them.

    ``attempt`` reads through the pipeline, then calls ``multi()`` and
    ``execute()`` itself if it has something to write. Its own exceptions
    propagate; repeated conflicts raise ``RuntimeError(conflict)``.
    """
    for _ in range(_WATCH_ATTEMPTS):
        with client.pipeline() as pipe:
            try:
                pipe.watch(*keys)
                return attempt(pipe)
            except redis.WatchError:
                continue
    raise RuntimeError(conflict)


def redact_url_credentials(url: str) -> str:
    """Keep the Redis endpoint while removing credentials and URL options."""
    try:
        parsed = urlsplit(url)
        host_part = parsed.netloc.rsplit("@", 1)[-1]
        return urlunsplit((parsed.scheme, host_part, parsed.path, "", ""))
    except Exception:
        return "redacted"


def connect_redis(
    component: str,
    redis_url: str | None = None,
    max_connections: int = 50,
    allow_fallback: bool = True,
    fallback_description: str = "in-memory storage",
    verify_connection: bool = True,
) -> Any | None:
    """Create a pooled Redis client with an optional connectivity check.

    Args:
        component: Name used in log messages (e.g. "RBAC Manager")
        redis_url: Redis URL (default: ``REDIS_URL`` env or localhost)
        max_connections: Connection pool size
        allow_fallback: Return None instead of raising when Redis is unusable
        fallback_description: What the caller falls back to, for the log
        verify_connection: Ping before returning the client

    Returns:
        A connected ``redis.Redis`` client, or None when falling back.

    Raises:
        ImportError: Redis library missing and fallback not allowed
        Exception: Connection failure when fallback is not allowed
    """
    if not REDIS_AVAILABLE:
        logger.warning(f"{component}: Redis library not available")
        if not allow_fallback:
            raise ImportError("Redis is required but not available")
        logger.info(f"{component}: Using {fallback_description}")
        return None

    redis_url = redis_url or os.getenv("REDIS_URL", DEFAULT_REDIS_URL)
    try:
        pool = ConnectionPool.from_url(
            redis_url,
            max_connections=max_connections,
            decode_responses=True,
            socket_connect_timeout=5,
            socket_timeout=5,
        )
        client = redis.Redis(connection_pool=pool)
        if verify_connection:
            client.ping()
    except Exception as e:
        logger.warning("%s: Redis connection failed (%s)", component, type(e).__name__)
        if not allow_fallback:
            raise
        logger.info(f"{component}: Falling back to {fallback_description}")
        return None

    endpoint = redact_url_credentials(redis_url)
    if verify_connection:
        logger.info("%s: Redis connected at %s", component, endpoint)
    else:
        logger.info("%s: Redis configured at %s", component, endpoint)
    return client
