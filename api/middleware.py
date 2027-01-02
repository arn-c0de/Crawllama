"""HTTP middleware stack for the CrawlLama API.

Holds the allowed-host / CORS-origin configuration, the custom middlewares
(security headers, CSRF origin check, audit, request log) and
``install_middleware`` which registers them in the correct order.
"""
import asyncio
import logging
import os
import sys
import threading
import time
from collections import Counter
from ipaddress import IPv6Address, ip_address

from fastapi import FastAPI, HTTPException, Request, status
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.middleware.trustedhost import TrustedHostMiddleware
from fastapi.responses import JSONResponse
from starlette.datastructures import Headers
from starlette.routing import Match
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from api.constants import MAX_DOCUMENT_FILE_BYTES, MAX_REQUEST_BODY_BYTES
from api.dependencies import DistributedRateLimitExceeded
from api.login_cookie import remembered_key
from api.security_config import (
    RATE_LIMIT_SECRET,
    _dev_bypass_allowed,
    _short_id,
    client_ip,
    env_true,
)
from core.audit_logger import get_audit_logger
from core.csrf_manager import validate_origin_header, validate_referer_header
from utils.secure_hash import hmac_sha256_hex

logger = logging.getLogger("crawllama")

audit_logger = get_audit_logger()

_DEV_CORS_ORIGINS = [
    "http://localhost:3000", "http://localhost:8000",
    "http://127.0.0.1:3000", "http://127.0.0.1:8000",
]


def _load_allowed_hosts() -> list[str]:
    """Allowed Host header values (no wildcard in production).

    0.0.0.0 is a bind address, never a valid Host header value, so it is not
    an allowed host here.
    """
    hosts = [h.strip() for h in os.getenv("ALLOWED_HOSTS", "localhost,127.0.0.1").split(",") if h.strip()]
    if "*" in hosts:
        raise ValueError("ALLOWED_HOSTS must name trusted hosts or domain patterns")
    # Add testserver only for the in-process test client (Starlette TestClient uses
    # Host: testserver). Never enabled outside an explicit test environment.
    if env_true("CRAWLLAMA_TESTING") or "PYTEST_CURRENT_TEST" in os.environ or "pytest" in sys.modules:
        hosts.append("testserver")
    return hosts


def _load_cors_origins() -> list[str]:
    """CORS origins. SECURITY: no wildcard default - must be configured in production."""
    cors_origins_env = os.getenv("ALLOWED_ORIGINS", "")
    if not cors_origins_env:
        logger.warning("No ALLOWED_ORIGINS set. Using development defaults. Set ALLOWED_ORIGINS for production!")
        return list(_DEV_CORS_ORIGINS)

    # Strip whitespace so " https://app.example" entries still match, and drop empties.
    origins = [o.strip() for o in cors_origins_env.split(",") if o.strip()]
    # SECURITY: a credentialed wildcard ("*" with allow_credentials=True) lets any
    # site read authenticated responses. Refuse it and fall back to safe defaults.
    if "*" in origins:
        logger.error(
            "ALLOWED_ORIGINS contains '*', which is unsafe with credentialed CORS. "
            "Ignoring the wildcard and using restrictive localhost defaults instead."
        )
        origins = [o for o in origins if o != "*"]
    return origins or list(_DEV_CORS_ORIGINS)


ALLOWED_HOSTS_LIST = _load_allowed_hosts()
ALLOWED_ORIGINS = _load_cors_origins()

# Paths exempt from rate limiting and audit logging (public docs/health endpoints)
PUBLIC_PATHS = frozenset({"/health", "/", "/docs", "/redoc", "/openapi.json"})
_REQUEST_BODY_TIMEOUT = 15
# Files take longer than JSON and may only go to these routes
_FILE_ROUTES = {("POST", "/documents/text"): (MAX_DOCUMENT_FILE_BYTES, 120)}
_MAX_BUFFERED_BODIES = 64
_MAX_BUFFERED_BODIES_PER_CLIENT = 8
_CHAT_STREAM_WRITE_TIMEOUT = 15


class RequestBodyLimitMiddleware:
    """Limit request bodies before FastAPI buffers or parses them."""

    def __init__(self, app: ASGIApp) -> None:
        self.app = app
        self._active = 0
        self._active_clients: Counter[str] = Counter()
        self._lock = threading.Lock()

    @staticmethod
    def _client_bucket(scope: Scope) -> str:
        # Use the peer reported by the ASGI server and its trusted proxy policy.
        client = scope.get("client")
        host = client[0] if client else ""
        try:
            address = ip_address(host)
        except ValueError:
            return host
        if isinstance(address, IPv6Address) and address.ipv4_mapped is not None:
            address = address.ipv4_mapped
        return str(address)

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        limit, timeout = _FILE_ROUTES.get(
            (scope.get("method", ""), scope.get("path", "")), (MAX_REQUEST_BODY_BYTES, _REQUEST_BODY_TIMEOUT)
        )
        detail = f"Request body exceeds {limit} bytes."
        close_headers = {"Connection": "close"} if scope.get("http_version") in ("1.0", "1.1") else {}
        headers = Headers(scope=scope)
        lengths = headers.getlist("content-length")
        declared_bytes = None
        if lengths:
            # At the ASGI boundary a declared length must be unambiguous ASCII decimal.
            length = lengths[0]
            if (len(lengths) != 1 or "transfer-encoding" in headers
                    or not length.isascii() or not length.isdecimal()):
                response = JSONResponse({"detail": "Invalid Content-Length."}, status_code=400, headers=close_headers)
                await response(scope, receive, send)
                return
            digits = length.lstrip("0") or "0"
            maximum = str(limit)
            if (len(digits), digits) > (len(maximum), maximum):
                response = JSONResponse({"detail": detail}, status_code=413, headers=close_headers)
                await response(scope, receive, send)
                return
            declared_bytes = int(digits)

        received_bytes = 0
        loop = asyncio.get_running_loop()
        deadline = None
        reading = False
        finished = False
        aborted = False
        response_started = False
        client_bucket = self._client_bucket(scope)

        def release() -> None:
            nonlocal reading
            if reading:
                with self._lock:
                    self._active -= 1
                    self._active_clients[client_bucket] -= 1
                    if not self._active_clients[client_bucket]:
                        del self._active_clients[client_bucket]
                reading = False

        async def receive_with_limit() -> Message:
            nonlocal received_bytes, deadline, reading, finished, aborted
            if aborted:
                return {"type": "http.disconnect"}
            if finished or response_started:
                return await receive()
            if deadline is None:
                with self._lock:
                    if self._active_clients[client_bucket] >= _MAX_BUFFERED_BODIES_PER_CLIENT:
                        aborted = True
                        raise HTTPException(429, "Too many concurrent request bodies from this client.",
                                            headers={**close_headers, "Retry-After": "1"})
                    if self._active >= _MAX_BUFFERED_BODIES:
                        aborted = True
                        raise HTTPException(503, "Request body capacity reached. Try again.",
                                            headers={**close_headers, "Retry-After": "1"})
                    self._active += 1
                    self._active_clients[client_bucket] += 1
                    reading = True
                deadline = loop.time() + timeout
            try:
                if loop.time() >= deadline:
                    raise TimeoutError
                async with asyncio.timeout_at(deadline):
                    message = await receive()
            except TimeoutError:
                aborted = True
                raise HTTPException(408, "Timed out while reading the request body.", headers=close_headers) from None
            if message["type"] == "http.request":
                received_bytes += len(message.get("body", b""))
                finished = not message.get("more_body", False)
                if received_bytes > limit:
                    aborted = True
                    raise HTTPException(status_code=413, detail=detail, headers=close_headers)
                if declared_bytes is not None and (
                    received_bytes > declared_bytes or (finished and received_bytes != declared_bytes)
                ):
                    aborted = True
                    raise HTTPException(400, "Content-Length does not match request body.", headers=close_headers)
            elif message["type"] == "http.disconnect":
                aborted = True
            return message

        async def send_with_release(message: Message) -> None:
            nonlocal response_started
            if message["type"] == "http.response.start":
                response_started = True
                release()
            await send(message)

        try:
            await self.app(scope, receive_with_limit, send_with_release)
        finally:
            release()


class ChatStreamWriteDeadlineMiddleware:
    """Apply a deadline at the actual ASGI send boundary for NDJSON streams."""

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        is_chat_stream = False

        async def send_with_deadline(message: Message) -> None:
            nonlocal is_chat_stream
            if message["type"] == "http.response.start":
                content_type = Headers(raw=message.get("headers", [])).get("content-type", "")
                is_chat_stream = content_type.split(";", 1)[0].strip().lower() == "application/x-ndjson"
            if is_chat_stream:
                async with asyncio.timeout(_CHAT_STREAM_WRITE_TIMEOUT):
                    await send(message)
            else:
                await send(message)

        await self.app(scope, receive, send_with_deadline)


# Content Security Policy - Prevent XSS attacks
_CONTENT_SECURITY_POLICY = (
    "default-src 'self'; "
    "script-src 'self'; "  # No 'unsafe-inline' for better XSS protection
    "style-src 'self' 'unsafe-inline'; "  # Still needed for inline styles
    "img-src 'self' data:; "
    "connect-src 'self'; "
    "font-src 'self' data:; "
    "object-src 'none'; "  # Block plugins
    "base-uri 'self'; "  # Prevent base tag injection
    "form-action 'self'; "  # Restrict form submissions
    "frame-ancestors 'none'; "  # Prevent clickjacking
)
# Only sent over HTTPS: on a plain-HTTP deployment the browser would upgrade
# /static/js/app.js and every fetch() to https and the UI would stop working.
_CSP_UPGRADE = "upgrade-insecure-requests;"

# Headers set on every response
_SECURITY_HEADERS = {
    # Prevent MIME type sniffing
    "X-Content-Type-Options": "nosniff",
    # Prevent clickjacking
    "X-Frame-Options": "DENY",
    # XSS Protection (legacy but still useful)
    "X-XSS-Protection": "1; mode=block",
    # Referrer Policy - Control information leakage
    "Referrer-Policy": "strict-origin-when-cross-origin",
    # Permissions Policy - Disable unnecessary browser features
    "Permissions-Policy": (
        "geolocation=(), "
        "microphone=(), "
        "camera=(), "
        "payment=(), "
        "usb=(), "
        "magnetometer=()"
    ),
}

_HSTS_VALUE = "max-age=31536000; includeSubDomains; preload"

# Methods that never change state and therefore need no CSRF origin check
_CSRF_SAFE_METHODS = frozenset({"GET", "HEAD", "OPTIONS"})


async def add_security_headers(request: Request, call_next):
    """Add security headers to all responses."""
    response = await call_next(request)

    # Protected responses can depend on X-API-Key even for the same URL.
    if request.url.path not in PUBLIC_PATHS:
        # The page's own files are the same for everyone: the browser may keep
        # them, but asks (ETag) before each use, so an update shows at once.
        static = request.url.path.startswith("/static/") and response.status_code in (200, 304)
        response.headers["Cache-Control"] = "no-cache" if static else "no-store"

    for name, value in _SECURITY_HEADERS.items():
        response.headers[name] = value

    csp = _CONTENT_SECURITY_POLICY
    # HSTS / HTTPS upgrade - only when the request came in over HTTPS
    if request.url.scheme == "https":
        csp += _CSP_UPGRADE
        response.headers["Strict-Transport-Security"] = _HSTS_VALUE
    # h11 rejects a header value that ends in whitespace and drops the response.
    response.headers["Content-Security-Policy"] = csp.strip()

    return response


def _csrf_forbidden(detail: str) -> JSONResponse:
    return JSONResponse(status_code=status.HTTP_403_FORBIDDEN, content={"detail": detail})


async def csrf_origin_referer_middleware(request: Request, call_next):
    """
    Validate Origin and Referer headers for state-changing requests.

    Provides CSRF protection by ensuring requests originate from trusted sources.
    Only applies to POST, PUT, PATCH, DELETE methods.
    """
    # Skip for safe methods (GET, HEAD, OPTIONS)
    if request.method in _CSRF_SAFE_METHODS:
        return await call_next(request)

    if request.url.path in PUBLIC_PATHS:
        return await call_next(request)

    same_origin = f"{request.url.scheme}://{request.url.netloc}"
    allowed_origins = [*ALLOWED_ORIGINS, same_origin]
    origin = request.headers.get("Origin")
    referer = request.headers.get("Referer")
    if origin is not None:
        if not validate_origin_header(origin, allowed_origins):
            logger.warning("CSRF: Invalid Origin header")
            return _csrf_forbidden("Invalid Origin header. CSRF protection triggered.")
        return await call_next(request)
    if referer is not None:
        if not validate_referer_header(referer, allowed_origins):
            logger.warning("CSRF: Invalid Referer header")
            return _csrf_forbidden("Invalid Referer header. CSRF protection triggered.")
        return await call_next(request)

    # Keep headerless CLI requests working where no browser origin is required.
    if request.headers.get("Sec-Fetch-Site") in (None, "same-origin") and (
        request.url.path == "/csrf-token" or _dev_bypass_allowed(request)
    ):
        return await call_next(request)
    logger.warning("CSRF: Missing Origin and Referer headers for state-changing request")
    return _csrf_forbidden(
        "Missing Origin/Referer header. CSRF protection requires these headers for state-changing requests."
    )


def _log_endpoint(request: Request) -> str:
    """Use a server-defined route template even for pre-routing rejections."""
    route = request.scope.get("route")
    if route is None:
        for candidate in request.app.routes:
            match, child_scope = candidate.matches(request.scope)
            if match == Match.FULL:
                route = child_scope.get("route", candidate)
                break
    return getattr(route, "path", None) or "<unmatched>"


async def audit_logging_middleware(request: Request, call_next):
    """
    Audit logging middleware for security and compliance.

    Logs all API requests with user, endpoint, status, and timing information.
    """
    # Skip audit logging for health check and static files
    if request.url.path in PUBLIC_PATHS:
        return await call_next(request)

    start_time = time.monotonic()

    # Callers without a key are identified by their address
    peer = client_ip(request)
    api_key = request.headers.get("X-API-Key") or remembered_key(request) or ""
    user_id = _short_id(hmac_sha256_hex(api_key, key=RATE_LIMIT_SECRET)) if api_key else peer

    response = None
    error = None
    try:
        response = await call_next(request)
        return response
    except (Exception, asyncio.CancelledError) as e:
        error = type(e).__name__
        raise
    finally:
        response_time = time.monotonic() - start_time
        status_code = response.status_code if response else 500
        try:
            audit_logger.log_api_request(
                user_id=user_id,
                endpoint=_log_endpoint(request),
                method=request.method,
                status_code=status_code,
                response_time=response_time,
                ip_address=peer,
                error=error
            )
        except Exception as audit_error:
            logger.error("Audit logging failed (%s)", type(audit_error).__name__)


async def request_validation_response(request: Request, exc: RequestValidationError) -> JSONResponse:
    # A missing field can attach the entire submitted body to the error's input.
    details = [
        {key: error[key] for key in ("loc", "msg", "type")}
        for error in exc.errors()
    ]
    return JSONResponse(status_code=422, content={"detail": details})


async def distributed_rate_limit_response(request: Request, exc: DistributedRateLimitExceeded) -> JSONResponse:
    return JSONResponse(
        status_code=exc.status_code,
        content={"detail": exc.detail, "retry_after": exc.retry_after, "reset_at": exc.reset_at},
        headers=exc.headers,
    )


async def log_requests(request: Request, call_next):
    """Log all requests with timing."""
    start_time = time.monotonic()

    try:
        response = await call_next(request)
        duration = time.monotonic() - start_time
        logger.info(
            f"Response: {request.method} {_log_endpoint(request)} "
            f"Status: {response.status_code} Duration: {duration:.3f}s"
        )
        response.headers["X-Process-Time"] = str(duration)
        return response
    except Exception as e:
        logger.error("Request failed: %s %s (%s)", request.method, _log_endpoint(request), type(e).__name__)
        raise


def install_middleware(app: FastAPI) -> None:
    """Register the middleware stack on ``app``.

    Starlette makes the LAST registered middleware the OUTERMOST one, so
    registration runs from innermost to outermost. Resulting request flow
    (outer -> inner):
      stream write deadline -> CORS -> security headers -> request log -> audit -> CSRF origin check
      -> trusted host -> request body limit -> app
    This way 429 (rate limit) and 403 (CSRF) rejections are still audited and
    still carry security and CORS headers.
    """
    app.add_middleware(RequestBodyLimitMiddleware)
    app.add_middleware(TrustedHostMiddleware, allowed_hosts=ALLOWED_HOSTS_LIST)
    app.middleware("http")(csrf_origin_referer_middleware)
    # Starlette types a handler as taking ``Exception``; it only ever passes the registered class.
    app.add_exception_handler(
        RequestValidationError, request_validation_response,  # type: ignore[arg-type]  # Starlette stub gap
    )
    app.add_exception_handler(
        DistributedRateLimitExceeded, distributed_rate_limit_response,  # type: ignore[arg-type]  # Starlette stub gap
    )
    app.middleware("http")(audit_logging_middleware)
    app.middleware("http")(log_requests)
    app.middleware("http")(add_security_headers)
    app.add_middleware(
        CORSMiddleware,
        allow_origins=ALLOWED_ORIGINS,
        allow_credentials=True,
        allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE"],
        allow_headers=["Content-Type", "Authorization", "X-API-Key", "X-CSRF-Token", "X-Requested-With"],  # Whitelist instead of wildcard
    )
    app.add_middleware(ChatStreamWriteDeadlineMiddleware)
