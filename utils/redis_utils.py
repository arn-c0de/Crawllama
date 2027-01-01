"""Shared Redis connection setup for the security managers.

The API-key, RBAC and CSRF managers use pooled, decoding Redis clients.
Callers can verify connectivity at startup and select a fallback.
"""
from __future__ import annotations

import os
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from ipaddress import ip_address
from typing import Any, TypeVar
from urllib.parse import parse_qsl, urlsplit, urlunsplit

try:
    import redis
    from redis.connection import ConnectionPool
    REDIS_AVAILABLE = True
except ImportError:
    REDIS_AVAILABLE = False

from utils.logger import Logger
from utils.tor_mode import is_tor_enabled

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


def redis_tls_settings(url: str) -> dict[str, Any]:
    """Keep redis-py's URL options from weakening TLS verification."""
    try:
        parsed = urlsplit(url)
        if parsed.scheme != "rediss":
            return {}
        options = parse_qsl(parsed.query, keep_blank_values=True, max_num_fields=64)
    except ValueError:
        raise ValueError("Invalid Redis connection configuration") from None

    for name, value in options:
        if name == "ssl_cert_reqs" and value.lower() != "required":
            raise ValueError("Redis TLS requires certificate verification")
        if name == "ssl_check_hostname" and value.lower() not in {"yes", "true", "1"}:
            raise ValueError("Redis TLS requires hostname verification")
    return {"ssl_cert_reqs": "required", "ssl_check_hostname": True}


def _redis_endpoint_is_local(url: str) -> bool:
    """Whether the URL guarantees a loopback or Unix-socket connection."""
    try:
        target = urlsplit(url)
        options = dict(parse_qsl(target.query, max_num_fields=64))
        if not options.keys() & {"host", "path", "connection_class"}:
            if target.scheme == "unix" and target.path.startswith("/"):
                return True
            if target.scheme in {"redis", "rediss"} and target.hostname:
                return target.hostname == "localhost" or ip_address(target.hostname).is_loopback
    except ValueError:
        pass
    return False


def require_local_redis(url: str, *, tor_required: bool = False) -> None:
    """Reject Redis endpoints that could bypass Tor over the network."""
    if (tor_required or is_tor_enabled()) and not _redis_endpoint_is_local(url):
        raise ValueError("Tor mode requires Redis on a loopback address or Unix socket")


def require_secure_redis_transport(url: str) -> None:
    """Require verified TLS when Redis traffic leaves the machine."""
    try:
        target = urlsplit(url)
        if target.scheme == "rediss" and target.hostname:
            redis_tls_settings(url)
            return
        if _redis_endpoint_is_local(url):
            return
    except ValueError:
        raise ValueError("Strict mode requires valid Redis transport with TLS verification") from None
    raise ValueError("Strict mode requires rediss:// for non-local Redis")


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
        allow_fallback: Permit local fallback, except for explicit Redis in strict mode
        fallback_description: What the caller falls back to, for the log
        verify_connection: Ping before returning the client

    Returns:
        A connected ``redis.Redis`` client, or None when falling back.

    Raises:
        ImportError: Redis library missing and fallback not allowed
        SecurityStoreUnavailable: Redis connection failure when fallback is not allowed
    """
    configured_url = redis_url or os.getenv("REDIS_URL")
    strict_mode = os.getenv("SECURITY_STRICT_MODE", "false").lower() == "true"
    if not configured_url and (strict_mode or configured_url == ""):
        if not allow_fallback:
            raise SecurityStoreUnavailable(f"{component}: configure REDIS_URL for the required Redis store")
        logger.info("%s: Using %s", component, fallback_description)
        return None
    if strict_mode:
        allow_fallback = False

    if not REDIS_AVAILABLE:
        logger.warning(f"{component}: Redis library not available")
        if not allow_fallback:
            raise ImportError("Redis is required but not available")
        logger.info(f"{component}: Using {fallback_description}")
        return None

    redis_url = configured_url or DEFAULT_REDIS_URL
    require_local_redis(redis_url)
    # A bad security policy is a configuration error, not a network outage.
    tls_settings = redis_tls_settings(redis_url)
    try:
        pool = ConnectionPool.from_url(
            redis_url,
            max_connections=max_connections,
            decode_responses=True,
            socket_connect_timeout=5,
            socket_timeout=5,
            **tls_settings,
        )
        client = redis.Redis(connection_pool=pool)
        if verify_connection:
            client.ping()
    except Exception as e:
        logger.warning("%s: Redis connection failed (%s)", component, type(e).__name__)
        if not allow_fallback:
            raise SecurityStoreUnavailable(f"{component}: configured Redis is unavailable") from None
        logger.info(f"{component}: Falling back to {fallback_description}")
        return None

    endpoint = redact_url_credentials(redis_url)
    if verify_connection:
        logger.info("%s: Redis connected at %s", component, endpoint)
    else:
        logger.info("%s: Redis configured at %s", component, endpoint)
    return client
