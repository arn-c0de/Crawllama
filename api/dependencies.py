"""FastAPI auth and rate-limiting dependencies.

The rate-limit dependencies charge authenticated principals and use route
templates for distributed quotas. Failed authentication is tracked separately
by client IP.
"""
import asyncio
import hmac
import logging
import threading
import time
from collections import Counter
from collections.abc import AsyncIterator

from fastapi import Depends, Header, HTTPException, Request, Response, status

from api import runtime
from api.security_config import (
    API_KEY,
    AUTH_FAILURE_LIMIT,
    RATE_LIMIT,
    RATE_LIMIT_SECRET,
    _dev_bypass_allowed,
    _short_id,
    client_ip,
    derive_key_identity,
)
from api.worker_queue import WorkerQueueFull
from core.api_key_manager import get_api_key_manager
from core.audit_logger import get_audit_logger
from core.csrf_manager import get_csrf_manager
from core.memory.persistence import memory_write_policy
from core.rbac_manager import Role, get_rbac_manager
from utils.redis_rate_limiter import get_rate_limit_for_endpoint
from utils.redis_utils import SecurityStoreUnavailable, security_store_errors
from utils.secure_hash import hmac_sha256_hex
from utils.workers import WorkerLimit, run_worker

logger = logging.getLogger("crawllama")

csrf_manager = get_csrf_manager()
rbac_manager = get_rbac_manager()
api_key_manager = get_api_key_manager()

# Rate limiting (simple in-memory, use Redis for production)
request_counts: dict[str, list[float]] = {}
# Async lock prevents anyio/threadpool deadlocks in ASGI test environments.
rate_limit_lock = asyncio.Lock()
auth_failure_counts: dict[str, list[float]] = {}
_auth_lock = threading.Lock()
_auth_pending: Counter[str] = Counter()
_auth_workers = WorkerLimit(4)
_MAX_AUTH_OPERATIONS = 32

# Sliding window of the in-memory limiters, and the number of tracked keys
# above which idle ones are pruned
_WINDOW_SECONDS = 60
_MAX_TRACKED_KEYS = 1024


def _prune_idle_keys(counts: dict[str, list[float]], now: float, *, at_capacity: bool = False) -> None:
    """Bound memory: drop keys without activity inside the window.

    An attacker rotating API keys/IPs would otherwise grow the dict unbounded.
    """
    if not at_capacity and len(counts) < _MAX_TRACKED_KEYS:
        return
    idle = [k for k, stamps in counts.items() if not stamps or now - stamps[-1] >= _WINDOW_SECONDS]
    for k in idle:
        del counts[k]


def _recent_stamps(counts: dict[str, list[float]], key: str, now: float) -> list[float]:
    """The key's timestamps that are still inside the sliding window."""
    return [t for t in counts.get(key, []) if now - t < _WINDOW_SECONDS]


def _unauthorized() -> HTTPException:
    return HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail="Invalid or missing API key",
        headers={"WWW-Authenticate": "ApiKey"},
    )


async def _auth_failure_budget_ok(ip_address: str) -> bool:
    """Return False when this IP has exhausted its failed-auth budget for the window.

    Sliding 1-minute window. 429 responses are NOT counted as new failures, so a
    throttled IP recovers automatically once its recent failures age out.
    """
    with _auth_lock:
        return _has_auth_budget(ip_address, time.monotonic())


def _has_auth_budget(ip_address: str, now: float) -> bool:
    if (ip_address not in auth_failure_counts and ip_address not in _auth_pending
            and len(auth_failure_counts) + len(_auth_pending) >= _MAX_TRACKED_KEYS):
        _prune_idle_keys(auth_failure_counts, now, at_capacity=True)
        if len(auth_failure_counts.keys() | _auth_pending.keys()) >= _MAX_TRACKED_KEYS:
            return False
    return len(_recent_stamps(auth_failure_counts, ip_address, now)) + _auth_pending[ip_address] < AUTH_FAILURE_LIMIT


def _auth_throttled() -> HTTPException:
    return HTTPException(status.HTTP_429_TOO_MANY_REQUESTS, "Too many failed authentication attempts. Try again later.",
                         headers={"Retry-After": str(_WINDOW_SECONDS)})


class _AuthenticationAttempt:
    """Reserve unfinished validations against both the IP and process limits."""

    def __init__(self, ip_address: str) -> None:
        self.ip_address = ip_address
        self.failed = False

    async def acquire(self) -> None:
        with _auth_lock:
            if not _has_auth_budget(self.ip_address, time.monotonic()):
                raise _auth_throttled()
            if _auth_pending.total() >= _MAX_AUTH_OPERATIONS:
                raise WorkerQueueFull()
            _auth_pending[self.ip_address] += 1

    def release(self) -> None:
        with _auth_lock:
            ip = self.ip_address
            _auth_pending[ip] -= 1
            if not _auth_pending[ip]:
                del _auth_pending[ip]
            if self.failed:
                now = time.monotonic()
                auth_failure_counts[ip] = [*_recent_stamps(auth_failure_counts, ip, now), now]

    def verify(self, api_key: str | None) -> tuple[bool, str | None]:
        result = _validate_managed_key(api_key) if api_key else (False, None)
        if not result[0]:
            self.failed = True
            _audit("log_authentication", user_id="anonymous", status="failure", ip_address=self.ip_address,
                   error="invalid_api_key" if api_key else "missing_api_key")
        return result


def _audit(method: str, **event) -> None:
    """Write a security event; a failing audit log must not change the response."""
    try:
        getattr(get_audit_logger(), method)(**event)
    except Exception as error:
        logger.error("Audit logging failed (%s)", type(error).__name__)


def _is_bootstrap_key(api_key: str) -> bool:
    """Constant-time check against the bootstrap key (bytes: non-ASCII safe)."""
    return hmac.compare_digest(api_key.encode("utf-8"), API_KEY.encode("utf-8"))


def _validate_managed_key(api_key: str) -> tuple[bool, str | None]:
    try:
        return api_key_manager.validate_key(api_key)
    except Exception as error:
        logger.error("API key validation backend error (%s)", type(error).__name__)
        raise SecurityStoreUnavailable("API key validation temporarily unavailable") from error


def principal_for_key(api_key: str) -> str:
    """Resolve the RBAC identity for administration or an already authenticated key.

    Issued keys continue to identify their account after revocation or expiry.
    Authentication separately checks whether the key can still be used.
    """
    if not _is_bootstrap_key(api_key):
        with security_store_errors("API key ownership lookup temporarily unavailable"):
            if owner_id := api_key_manager.get_issued_key_owner(api_key):
                return owner_id
    return derive_key_identity(api_key)


async def verify_api_key(request: Request, x_api_key: str | None = Header(None)):
    """Verify API key for authentication.

    Accepts two kinds of credentials:

    1. The bootstrap key (``CRAWLLAMA_API_KEY``), compared in constant time.
    2. Any active, non-expired key issued through the rotation-capable
       :class:`APIKeyManager` (``/admin/api-keys/*``).

    Returns the authenticated plaintext key (needed for rotation/revocation)
    and stores the principal it acts for in ``request.state.principal_id``
    (read it through the :func:`get_principal_id` dependency).
    """
    # Skip API key check in DEV_MODE — but only for loopback clients
    if _dev_bypass_allowed(request):
        request.state.principal_id = derive_key_identity("dev")
        return "dev"

    ip_address = client_ip(request)

    # 1. Constant-time comparison against the bootstrap key (prevents timing
    #    side-channel recovery of the shared secret).
    #    Compare bytes: compare_digest raises TypeError on non-ASCII str input.
    if x_api_key and _is_bootstrap_key(x_api_key):
        if not await _auth_failure_budget_ok(ip_address):
            raise _auth_throttled()
        request.state.principal_id = derive_key_identity(x_api_key)
        return x_api_key

    # 2. Validate against the rotation manager (multi-key, expiry, revocation).
    attempt = _AuthenticationAttempt(ip_address)
    is_valid, owner_id = await run_worker((attempt, _auth_workers.semaphore()), attempt.verify, x_api_key)

    if is_valid and x_api_key:
        # Managed keys act for the principal they were issued to, so roles and
        # key ownership follow the owner instead of each individual key.
        request.state.principal_id = owner_id or derive_key_identity(x_api_key)
        return x_api_key

    raise _unauthorized()


def verify_csrf_token(
    request: Request,
    x_csrf_token: str | None = Header(None),
    api_key: str = Depends(verify_api_key)
) -> str:
    """Verify CSRF token for state-changing operations.
    
    Args:
        x_csrf_token: CSRF token from X-CSRF-Token header
        api_key: Authenticated API key
        
    Returns:
        The validated CSRF token
        
    Raises:
        HTTPException: If CSRF token is invalid or missing
    """
    # Skip in DEV_MODE — but only for loopback clients
    if _dev_bypass_allowed(request):
        return "dev"

    if not x_csrf_token:
        logger.warning("CSRF token missing in request")
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="CSRF token required for this operation. Get token from /csrf-token endpoint."
        )
    
    # Use hashed API key as user ID for CSRF validation
    user_id = derive_key_identity(api_key)
    
    # Validate token
    if not csrf_manager.validate_token(user_id, x_csrf_token):
        logger.warning("Invalid CSRF token")
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Invalid or expired CSRF token. Request a new token from /csrf-token endpoint."
        )
    
    return x_csrf_token


class _RoleChecker:
    """Dependency that lets a request through only with ``required_role`` or above."""

    def __init__(self, required_role: Role) -> None:
        #: read by the route-authorization test to see what each route demands
        self.required_role = required_role

    def __call__(self, request: Request, api_key: str = Depends(verify_api_key)) -> str:
        """Check if user has required role.

        Args:
            api_key: Authenticated API key

        Returns:
            The API key if authorized

        Raises:
            HTTPException: If user lacks required permissions
        """
        required_role = self.required_role
        # Skip in DEV_MODE — but only for loopback clients
        if _dev_bypass_allowed(request):
            return api_key

        # Get the role of the principal this key acts for
        user_id = get_principal_id(request, api_key)
        user_role = rbac_manager.get_role(user_id)
        
        # Check permission
        if not rbac_manager.check_permission(user_id, required_role):
            _audit("log_authorization", user_id=_short_id(user_id), role=user_role.value,
                   endpoint=getattr(request.scope.get("route"), "path", "<unmatched>"),
                   status="failure", required_role=required_role.value)
            logger.warning(
                f"Access denied: user role {user_role.value} "
                f"attempted to access {required_role.value}-only endpoint"
            )
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail=f"Insufficient permissions. This endpoint requires {required_role.value} role. "
                       f"Your role: {user_role.value}"
            )

        return api_key


def verify_role(required_role: Role) -> _RoleChecker:
    """Create a dependency that verifies user has required role.

    Args:
        required_role: Minimum role required for access

    Returns:
        A FastAPI dependency
    """
    return _RoleChecker(required_role)


class DistributedRateLimitExceeded(HTTPException):
    def __init__(self, limit: int, window: int, info: dict, headers: dict[str, str]):
        super().__init__(
            status.HTTP_429_TOO_MANY_REQUESTS,
            detail=f"Rate limit exceeded. Maximum {limit} requests per {window} seconds.",
            headers={**headers, "Retry-After": str(info["retry_after"])},
        )
        self.retry_after = info["retry_after"]
        self.reset_at = info["reset_at"]


async def check_rate_limit(request: Request, response: Response, api_key: str = Depends(verify_api_key)):
    """Apply the authenticated account's quotas, including across key rotations.

    Two limits apply on purpose: ``RATE_LIMIT`` per principal over all
    endpoints in this process, then, with Redis, the stricter per-endpoint
    limit shared by all workers. The first needs no Redis and still holds
    when Redis is down; the second caps expensive endpoints.
    """
    if _dev_bypass_allowed(request):
        identity = f"ip:{client_ip(request)}"
    else:
        identity = f"principal:{get_principal_id(request, api_key)}"
    key = hmac_sha256_hex(identity, key=RATE_LIMIT_SECRET)
    current_time = time.monotonic()

    # Thread-safe rate limiting
    async with rate_limit_lock:
        if key not in request_counts:
            _prune_idle_keys(request_counts, current_time)
            if len(request_counts) >= _MAX_TRACKED_KEYS:
                raise HTTPException(
                    status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                    detail="Rate limit tracking capacity reached. Try again later.",
                )
        recent = _recent_stamps(request_counts, key, current_time)
        if len(recent) >= RATE_LIMIT:
            # SECURITY: Hash API key before logging to prevent exposure
            # lgtm[py/clear-text-logging-sensitive-data] - API key is hashed before logging
            logger.warning("Rate limit exceeded for API principal")
            raise HTTPException(
                status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                detail=f"Rate limit exceeded. Maximum {RATE_LIMIT} requests per minute."
            )

        recent.append(current_time)
        request_counts[key] = recent

    limiter = runtime.redis_rate_limiter
    if limiter is not None:
        # FastAPI resolves the route before running dependencies. Path
        # parameters must never generate independent quota buckets.
        endpoint = getattr(request.scope.get("route"), "path", "default")
        limit, window = get_rate_limit_for_endpoint(endpoint)
        allowed, info = await asyncio.to_thread(limiter.check_rate_limit, key, endpoint, limit, window)
        headers = {
            "X-RateLimit-Limit": str(limit),
            "X-RateLimit-Remaining": str(info["remaining"]),
            "X-RateLimit-Reset": str(info["reset_at"]),
        }
        if not allowed:
            raise DistributedRateLimitExceeded(limit, window, info, headers)
        response.headers.update(headers)

    return key


def get_principal_id(request: Request, api_key: str = Depends(verify_api_key)) -> str:
    """Dependency: the principal the authenticated key acts for (see verify_api_key)."""
    principal_id = getattr(request.state, "principal_id", None)
    return principal_id or principal_for_key(api_key)


def _query_can_write_memory(
    request: Request,
    api_key: str = Depends(verify_api_key),
    x_csrf_token: str | None = Header(None),
) -> bool:
    if _dev_bypass_allowed(request):
        return True
    return bool(
        x_csrf_token
        and rbac_manager.check_permission(get_principal_id(request, api_key), Role.USER)
        and csrf_manager.validate_token(derive_key_identity(api_key), x_csrf_token)
    )


async def _apply_query_memory_policy(
    allowed: bool = Depends(_query_can_write_memory),
) -> AsyncIterator[None]:
    with memory_write_policy(allowed):
        yield


# Route guard sets. The order is the order in which a client sees errors:
# 429 (rate limit) before 403 (CSRF) before 403 (role).
ADMIN_READ = [Depends(check_rate_limit), Depends(verify_role(Role.ADMIN))]
ADMIN_WRITE = [Depends(check_rate_limit), Depends(verify_csrf_token), Depends(verify_role(Role.ADMIN))]
USER_WRITE = [Depends(check_rate_limit), Depends(verify_csrf_token), Depends(verify_role(Role.USER))]
AUTHENTICATED_WRITE = [Depends(check_rate_limit), Depends(verify_csrf_token)]
QUERY_ACCESS = [Depends(check_rate_limit), Depends(_apply_query_memory_policy)]
