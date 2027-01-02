"""Safe fetch wrapper combining all security and reliability features."""
import threading
import time
from collections.abc import Callable
from contextvars import ContextVar
from urllib.parse import urljoin, urlparse, urlunparse

import requests
from requests.adapters import HTTPAdapter
from requests.utils import select_proxy
from tenacity import Retrying, retry_if_exception, stop_after_attempt, wait_exponential

from utils import tor_mode
from utils.domain_blacklist import is_url_not_blacklisted
from utils.http_response import NoRedirectSession, read_response_body
from utils.logger import Logger
from utils.proxy_validator import ProxyValidator
from utils.rate_limiter import ROBOTS_MAX_SIZE_MB, RequestThrottler
from utils.units import bytes_to_mb, mb_to_bytes
from utils.validators import (
    ascii_hostname,
    sanitize_exception_message,
    validate_url_ssrf_safe_pinned,
)

logger = Logger.get(__name__)

# User-Agent sent by the fetcher unless the caller configures another one
DEFAULT_USER_AGENT = "CrawlLama/1.0 (AI Research Tool)"

# Only ordinary negotiation headers travel to a different origin. Custom
# headers may contain service-specific tokens under arbitrary names.
_CROSS_ORIGIN_HEADERS = {"accept", "accept-language", "accept-encoding", "user-agent"}
_BODY_HEADERS = {"content-length", "content-type", "content-encoding", "transfer-encoding", "expect"}
_BODY_ARGUMENTS = ("data", "json", "files")


def _is_retryable_error(exc: BaseException) -> bool:
    """Retry network errors and 5xx/429 responses, but not other 4xx errors."""
    if isinstance(exc, requests.HTTPError) and exc.response is not None:
        code = exc.response.status_code
        return code >= 500 or code == 429
    return isinstance(exc, (requests.RequestException, ConnectionError))

# HTTP status codes that indicate a redirect we must validate manually
REDIRECT_STATUS_CODES = (301, 302, 303, 307, 308)

# Idempotent requests are attempted this often, with exponential backoff
_MAX_REQUEST_ATTEMPTS = 3
_MAX_FAILURE_DOMAINS = 1024
_DNS_FAILURE_COOLDOWN = 900
_RETRY_BACKOFF = {"multiplier": 1, "min": 2, "max": 10}

# Methods that are safe to replay after a timeout
_RETRYABLE_METHODS = frozenset({"GET", "HEAD", "OPTIONS", "PUT", "DELETE", "TRACE"})


class ResponseTooLargeError(ValueError):
    """The response is larger than the caller's ``max_size_mb`` limit."""


class _ManualRedirectSession(NoRedirectSession):
    """Leave redirect handling and body limits to SafeFetcher."""

    def merge_environment_settings(self, url, proxies, stream, verify, cert):
        # SafeFetcher already selected the proxy for this hop. Preserve Requests'
        # other environment settings (including CA bundles) without importing
        # environment proxies into the caller's mapping.
        settings = super().merge_environment_settings(url, {}, stream, verify, cert)
        settings["proxies"] = proxies or {}
        return settings


class _PinnedIPAdapter(HTTPAdapter):
    """Force every connection to a pre-validated IP address.

    SSRF validation resolves the hostname and approves its IP(s); without
    pinning, ``requests`` would re-resolve the hostname when it actually
    connects, so an attacker controlling DNS (short TTL / round-robin) can
    return a public IP for validation and an internal IP (e.g. 169.254.169.254)
    for the fetch — a DNS-rebinding SSRF.

    This adapter connects to ``pinned_ip`` while keeping the original hostname
    for TLS SNI and certificate verification (``server_hostname`` /
    ``assert_hostname``), so HTTPS verification is preserved.
    """

    def __init__(self, hostname: str, pinned_ip: str, **kwargs):
        self._hostname = ascii_hostname(hostname)
        self._pinned_ip = pinned_ip
        super().__init__(**kwargs)

    def init_poolmanager(self, *args, **kwargs):
        kwargs["server_hostname"] = self._hostname
        kwargs["assert_hostname"] = self._hostname
        super().init_poolmanager(*args, **kwargs)

    def send(
        self,
        request: requests.PreparedRequest,
        stream: bool = False,
        timeout: float | tuple[float | None, float | None] | None = None,
        verify: bool | str = True,
        cert: str | tuple[str, str] | None = None,
        proxies: dict[str, str] | None = None,
    ) -> requests.Response:
        url = request.url
        parsed = urlparse(url or "")
        if url is None or parsed.hostname != self._hostname:
            raise ValueError("Prepared hostname differs from validated hostname")
        ip = f"[{self._pinned_ip}]" if ":" in self._pinned_ip else self._pinned_ip
        netloc = ip + (f":{parsed.port}" if parsed.port is not None else "")
        pinned_request = request.copy()
        pinned_request.url = urlunparse(parsed._replace(netloc=netloc))
        pinned_request.headers["Host"] = parsed.netloc.rsplit("@", 1)[-1]
        response = super().send(
            pinned_request, stream=stream, timeout=timeout, verify=verify, cert=cert, proxies=proxies,
        )
        response.url = url
        response.request = request
        return response


# Resolver messages for a host that does not exist (Linux/glibc, macOS, Windows)
_NONEXISTENT_HOST_MARKERS = (
    "name or service not known", "nodename nor servname", "no address associated",
    "errno 11001", "[errno -2]", "[errno 8]",
)
_TRANSIENT_NETWORK_MARKERS = ("temporary failure", "try again", "errno 11002", "[errno -3]", "unreachable")


def _origin(url: str) -> tuple[str, str | None, int]:
    parsed = urlparse(url)
    default_port = 443 if parsed.scheme == "https" else 80
    return parsed.scheme, parsed.hostname, parsed.port if parsed.port is not None else default_port


class SafeFetcher:
    """Secure HTTP client with all safety features enabled."""

    def __init__(
        self,
        use_rate_limiting: bool = True,
        use_blacklist: bool = True,
        use_robots: bool = True,
        use_proxy: bool = True,
        user_agent: str = DEFAULT_USER_AGENT,
        circuit_breaker_timeout: int = 300,  # 5 minutes default
        allowed_domains: set[str] | None = None,
        requests_per_second: float = 1.0,
        respect_robots: bool = True,
    ):
        """
        Initialize safe fetcher.

        Args:
            use_rate_limiting: Enable rate limiting
            use_blacklist: Enable domain blacklist
            use_robots: Respect robots.txt
            use_proxy: Use proxy if configured
            user_agent: User agent string
            circuit_breaker_timeout: Seconds to wait before retrying failed domains
        """
        self.use_rate_limiting = use_rate_limiting
        self.use_blacklist = use_blacklist
        self.use_robots = use_robots
        self._request_proxies: ContextVar[dict | None] = ContextVar("request_proxies", default=None)
        self.use_proxy = use_proxy
        self.user_agent = user_agent
        self.circuit_breaker_timeout = circuit_breaker_timeout
        self.allowed_domains = set(allowed_domains) if allowed_domains else None

        # Circuit breaker: track failed domains. The fetcher is shared across
        # worker threads (see AsyncFetcher), so mutations are lock-protected.
        self.failed_domains: dict[str, float] = {}  # domain -> timestamp of last failure
        self.permanent_failures: dict[str, float] = {}  # confirmed nonexistent hosts
        self._failure_lock = threading.Lock()

        # Per-instance throttler (rate limiting + robots)
        self.throttler = RequestThrottler(
            requests_per_second=requests_per_second,
            user_agent=user_agent,
            respect_robots=use_robots and respect_robots,
            robots_fetch=self._fetch_robots if use_robots else None,
        )

        # Load proxy configuration
        self.proxy_validator = ProxyValidator.load_from_env() if use_proxy else None

    def _fetch_robots(self, url: str) -> requests.Response | None:
        # A separate fetcher applies the same network policies without
        # re-entering this robots checker while it holds its lock.
        fetcher = SafeFetcher(
            use_rate_limiting=False,
            use_blacklist=self.use_blacklist,
            use_robots=False,
            use_proxy=self.use_proxy,
            user_agent=self.user_agent,
            allowed_domains=self.allowed_domains,
        )
        return fetcher.get(
            url, max_size_mb=ROBOTS_MAX_SIZE_MB, allow_client_errors=True, proxies=self._request_proxies.get()
        )

    def _get_domain(self, url: str) -> str:
        """Circuit-breaker key of *url*: its host, plus an explicit port.

        Spelling variants of one host (case, trailing dot, credentials) share
        a key. The port stays: a dead service on one port says nothing about
        the others.
        """
        parsed = urlparse(url)
        host = (parsed.hostname or "").rstrip(".")
        if ":" in host:
            host = f"[{host}]"  # IPv6 literal: keep the port unambiguous
        try:
            port = parsed.port
        except ValueError:
            port = None
        return host if port is None else f"{host}:{port}"
    
    def _is_domain_blocked(self, domain: str) -> bool:
        """Check if domain is currently blocked by circuit breaker."""
        with self._failure_lock:
            missing = domain in self.permanent_failures
            failures = self.permanent_failures if missing else self.failed_domains
            last_failure = failures.get(domain)
            if last_failure is None:
                return False

            cooldown = max(self.circuit_breaker_timeout, _DNS_FAILURE_COOLDOWN) if missing else self.circuit_breaker_timeout
            remaining = cooldown - (time.monotonic() - last_failure)
            if remaining > 0:
                logger.debug(f"Domain blocked for another {remaining:.0f}s")  # lgtm[py/clear-text-logging-sensitive-data] - Domain omitted from logs
                return True

            # Timeout expired, remove from failed domains
            del failures[domain]
            return False

    def _record_failure(self, domain: str, is_permanent: bool = False):
        """Record a failure for circuit breaker."""
        with self._failure_lock:
            self.failed_domains.pop(domain, None)
            self.permanent_failures.pop(domain, None)
            failures = self.permanent_failures if is_permanent else self.failed_domains
            failures[domain] = time.monotonic()
            if len(failures) > _MAX_FAILURE_DOMAINS:
                del failures[next(iter(failures))]
        logger.debug("Domain lookup failure recorded")

    def _request_with_retry(
        self,
        method: str,
        url: str,
        timeout: int,
        headers: dict[str, str],
        pinned_ip: str | None = None,
        allow_client_errors: bool = False,
        **kwargs
    ) -> requests.Response:
        """
        Make HTTP request with retry logic.

        Args:
            method: HTTP method
            url: URL to fetch
            timeout: Request timeout
            headers: HTTP headers
            pinned_ip: Pre-validated IP to connect to (anti DNS-rebinding). When
                set (and no proxy is used) the connection is forced to this IP.
            **kwargs: Additional arguments

        Returns:
            Response object

        Raises:
            requests.RequestException: If request fails
        """
        # A timeout can occur after the server has committed an operation.
        # Also avoid replaying a consumed upload or generator on a read request.
        if method.upper() not in _RETRYABLE_METHODS or any(
            kwargs.get(argument) is not None for argument in _BODY_ARGUMENTS
        ):
            return self._request_once(method, url, timeout, headers, pinned_ip, allow_client_errors, **kwargs)

        attempts = Retrying(
            stop=stop_after_attempt(_MAX_REQUEST_ATTEMPTS),
            wait=wait_exponential(**_RETRY_BACKOFF),
            retry=retry_if_exception(_is_retryable_error),
            before_sleep=lambda state: logger.warning("Retrying HTTP request after attempt %d", state.attempt_number),
            reraise=True,
        )
        return attempts(self._request_once, method, url, timeout, headers, pinned_ip, allow_client_errors, **kwargs)

    def _request_once(
        self, method: str, url: str, timeout: int, headers: dict[str, str],
        pinned_ip: str | None, allow_client_errors: bool, **kwargs,
    ) -> requests.Response:
        if self.use_rate_limiting:
            self.throttler.wait_if_needed(url)
        session = _ManualRedirectSession()
        # Pin the connection to the validated IP, but only for direct (non-proxy)
        # requests — when a proxy/Tor is used the proxy performs resolution and
        # local IP pinning neither applies nor is desirable.
        if pinned_ip and not select_proxy(url, kwargs.get("proxies") or {}):
            hostname = urlparse(url).hostname or ""
            adapter = _PinnedIPAdapter(hostname, pinned_ip)
            session.mount("https://", adapter)
            session.mount("http://", adapter)
        response = None
        try:
            response = session.request(method, url, timeout=timeout, headers=headers, **kwargs)
            if not (allow_client_errors and 400 <= response.status_code < 500):
                response.raise_for_status()
        except BaseException:
            try:
                if response is not None:
                    response.close()
            finally:
                session.close()
            raise
        # Session is closed alongside the response (see _close_response_quietly).
        # Our own attribute, so the session lives exactly as long as the response that the
        # caller holds. requests.Response declares no such attribute and cannot be
        # subclassed here (the adapter creates it), hence the ignore.
        response._transport_session = session  # type: ignore[attr-defined]
        return response
    
    def _allowed_domains_list(self) -> list[str] | None:
        """Return allowed domains as a list for SSRF validation, or None."""
        return list(self.allowed_domains) if self.allowed_domains else None

    def _resolve_redirect_target(self, current_url: str, response: requests.Response) -> str | None:
        """Resolve the absolute redirect target from a redirect response.

        Returns None if the response has no Location header.
        """
        redirect_url = response.headers.get('Location')
        if not redirect_url:
            return None

        # Handle relative redirects
        return urljoin(current_url, redirect_url)

    def _assert_redirect_safe(self, redirect_url: str) -> str | None:
        """Validate a redirect target against SSRF; raise ValueError if unsafe.

        Returns the validated IP to pin the next hop's connection to (None in
        Tor mode).
        """
        is_safe, error, pinned_ip = self._validate_destination(redirect_url)
        if not is_safe:
            logger.error("SSRF protection blocked redirect (details suppressed)")  # lgtm[py/clear-text-logging-sensitive-data] - Redirect details omitted
            raise ValueError(f"SSRF protection: Redirect to dangerous URL blocked - {sanitize_exception_message(error or 'unsafe destination')}")
        # Redirect targets are subject to the same content policies as the initial URL
        self._enforce_content_policies(redirect_url)
        return pinned_ip

    @staticmethod
    def _redirected_request(
        status_code: int, method: str, headers: dict[str, str], kwargs: dict, *, cross_origin: bool,
    ) -> tuple[str, dict[str, str]]:
        """Method and headers of the next hop; removes from *kwargs* what must not follow it.

        Raises:
            ValueError: If a request body would travel to a different origin
        """
        # Discard every body source when switching to a retrieval request.
        # In particular, requests builds multipart bodies from files alone.
        if (
            (status_code == 303 and method.upper() not in {"HEAD", "GET"})
            or (status_code in (301, 302) and method.upper() == "POST")
        ):
            method = "GET"
            for argument in _BODY_ARGUMENTS:
                kwargs.pop(argument, None)
            headers = {k: v for k, v in headers.items() if k.lower() not in _BODY_HEADERS}

        if cross_origin:
            if any(kwargs.get(argument) is not None for argument in _BODY_ARGUMENTS):
                raise ValueError("Refusing to forward a request body to a different origin")
            headers = {k: v for k, v in headers.items() if k.lower() in _CROSS_ORIGIN_HEADERS}
            for argument in ("auth", "cert", "cookies"):
                kwargs.pop(argument, None)

        return method, headers

    def _validate_and_follow_redirects(
        self,
        initial_url: str,
        method: str,
        timeout: int,
        headers: dict[str, str],
        max_redirects: int = 5,
        initial_pinned_ip: str | None = None,
        redirect_allowed: Callable[[str], bool] | None = None,
        **kwargs
    ) -> requests.Response | None:
        """
        Manually follow redirects with SSRF validation on each hop.

        This prevents SSRF attacks via open redirects where:
        1. Initial URL is legitimate (https://trusted.com/redirect)
        2. Server redirects to dangerous URL (http://127.0.0.1/admin)
        3. Without validation, we'd follow the malicious redirect

        Args:
            initial_url: Starting URL
            method: HTTP method
            timeout: Request timeout
            headers: HTTP headers
            max_redirects: Maximum redirect hops (default: 5)
            **kwargs: Additional request arguments

        Returns:
            Final response or None if blocked

        Raises:
            ValueError: If redirect target fails SSRF validation
            requests.TooManyRedirects: If redirect chain exceeds max_redirects
        """
        current_url = initial_url
        current_pinned_ip = initial_pinned_ip
        redirect_count = 0

        # Disable automatic redirects - we'll handle them manually
        kwargs['allow_redirects'] = False

        # One initial request plus up to ``max_redirects`` followed redirects
        while redirect_count <= max_redirects:
            # Make request without following redirects, pinned to the validated IP
            response = self._request_with_retry(
                method=method,
                url=current_url,
                timeout=timeout,
                headers=headers,
                pinned_ip=current_pinned_ip,
                **kwargs
            )

            # If response is None (failed), return None
            if response is None:
                return None

            # Not a redirect, return the response
            if response.status_code not in REDIRECT_STATUS_CODES:
                return response

            try:
                redirect_url = self._resolve_redirect_target(current_url, response)
            except ValueError:
                self._close_response_quietly(response)
                raise
            if redirect_url is None:
                logger.warning("Redirect without Location header")  # lgtm[py/clear-text-logging-sensitive-data] - Redirect target omitted to avoid logging URL
                return response  # Return as-is

            if redirect_count == max_redirects:
                # This hop will not be followed: do not resolve or vet its target.
                self._close_response_quietly(response)
                break

            logger.info(f"Following redirect {redirect_count + 1}")  # lgtm[py/clear-text-logging-sensitive-data] - Redirect details omitted to avoid logging URLs

            # Release this hop's connection/session before the next request
            self._close_response_quietly(response)
            if redirect_allowed is not None and not redirect_allowed(redirect_url):
                raise ValueError("Redirect target is outside the permitted routes")

            method, headers = self._redirected_request(
                response.status_code, method, headers, kwargs,
                cross_origin=_origin(redirect_url) != _origin(current_url),
            )

            current_pinned_ip = self._assert_redirect_safe(redirect_url)

            # The redirect's Location controls the query string of the next hop.
            kwargs.pop("params", None)
            # NO_PROXY and the proxy decision apply to each hop's own host.
            self._apply_proxy(redirect_url, kwargs)

            # Update for next iteration
            current_url = redirect_url
            redirect_count += 1

        # Too many redirects
        logger.warning(f"Exceeded max redirects ({max_redirects})")  # lgtm[py/clear-text-logging-sensitive-data] - Initial URL omitted to avoid logging URLs
        raise requests.TooManyRedirects(f"Exceeded {max_redirects} redirects")

    def _enforce_pre_fetch_policies(self, url: str) -> tuple[str, str | None]:
        """Run all pre-request security checks; return (domain, pinned_ip).

        Checks (in order): SSRF validation, circuit breaker, blacklist, robots.txt.
        ``pinned_ip`` is the validated IP the fetch must connect to (None in Tor
        mode).

        Raises:
            ValueError: If any check blocks the URL
        """
        # SSRF Protection: Validate URL before any network operations
        is_safe, ssrf_error, pinned_ip = self._validate_destination(url)
        if not is_safe:
            logger.error("SSRF protection blocked request")
            raise ValueError(f"SSRF protection: {ssrf_error}")

        domain = self._get_domain(url)

        # Check circuit breaker first
        if self._is_domain_blocked(domain):
            logger.warning("URL blocked by circuit breaker")  # lgtm[py/clear-text-logging-sensitive-data] - URL content not logged
            raise ValueError("Domain temporarily unavailable")

        self._enforce_content_policies(url)
        return domain, pinned_ip

    def _enforce_content_policies(self, url: str) -> None:
        """Apply blacklist and robots.txt checks; raise ValueError if blocked."""
        if self.use_blacklist and not is_url_not_blacklisted(url):
            logger.warning("URL blocked by blacklist")  # lgtm[py/clear-text-logging-sensitive-data] - URL content not logged
            raise ValueError("URL is blacklisted")

        if self.use_robots and not self.throttler.can_fetch(url):
            logger.warning("URL disallowed by robots.txt")  # lgtm[py/clear-text-logging-sensitive-data] - URL content not logged
            raise ValueError("URL disallowed by robots.txt")

    def _prepare_headers_and_proxy(self, url: str, kwargs: dict) -> dict[str, str]:
        """Build request headers and add proxy settings to kwargs if needed."""
        headers = dict(kwargs.pop("headers", {}))
        headers.setdefault("User-Agent", self.user_agent)

        # Tor mode takes precedence over any user-configured proxy: every
        # request must go through Tor, regardless of when this fetcher
        # instance was created.
        self._apply_proxy(url, kwargs)
        return headers

    def _apply_proxy(self, url: str, kwargs: dict) -> None:
        """Set (or clear) ``kwargs["proxies"]`` for *url*: Tor, configured proxy or direct."""
        kwargs.pop("proxies", None)
        tor_proxies = tor_mode.requests_proxies()
        if tor_proxies:
            kwargs["proxies"] = tor_proxies
            logger.debug("Routing request through Tor")
        elif (explicit := self._request_proxies.get()) is not None:
            kwargs["proxies"] = explicit
        elif self.proxy_validator and (configured := self.proxy_validator.proxies_for_url(url)):
            kwargs["proxies"] = configured
            logger.debug("Using proxy for URL")  # lgtm[py/clear-text-logging-sensitive-data] - URL content not logged

    def _validate_destination(self, url: str) -> tuple[bool, str | None, str | None]:
        options: dict[str, dict[str, str]] = {}
        self._apply_proxy(url, options)
        # A regular proxy may resolve a public-looking name into its own private
        # network. Require a public literal and validate it without system DNS.
        if not tor_mode.is_tor_enabled() and select_proxy(url, options.get("proxies") or {}):
            return validate_url_ssrf_safe_pinned(
                url, allowed_domains=self._allowed_domains_list(), require_ip_literal=True,
            )
        return validate_url_ssrf_safe_pinned(
            url, allowed_domains=self._allowed_domains_list(), check_dns_rebinding=True,
        )

    def _send_request(
        self,
        url: str,
        method: str,
        timeout: int,
        headers: dict[str, str],
        allow_redirects: bool,
        max_redirects: int,
        pinned_ip: str | None = None,
        redirect_allowed: Callable[[str], bool] | None = None,
        **kwargs
    ) -> requests.Response | None:
        """Send the request, with manual redirect validation when redirects are allowed."""
        if allow_redirects:
            # Use manual redirect validation to prevent SSRF via open redirects
            return self._validate_and_follow_redirects(
                initial_url=url,
                method=method,
                timeout=timeout,
                headers=headers,
                max_redirects=max_redirects,
                initial_pinned_ip=pinned_ip,
                redirect_allowed=redirect_allowed,
                **kwargs
            )

        # Disable redirects entirely
        kwargs['allow_redirects'] = False
        return self._request_with_retry(
            method=method,
            url=url,
            timeout=timeout,
            headers=headers,
            pinned_ip=pinned_ip,
            **kwargs
        )

    def _check_content_length_header(self, response: requests.Response, max_size_mb: int) -> None:
        """SECURITY: Check Content-Length header before downloading.

        Raises:
            ValueError: If the declared size exceeds the limit
        """
        content_length = response.headers.get('Content-Length')
        if not content_length:
            return

        try:
            size_bytes = int(content_length)
        except ValueError:
            # Invalid Content-Length header - continue with streaming check
            # lgtm[py/clear-text-logging-sensitive-data] - Not logging content length to avoid false positive
            logger.warning("Invalid Content-Length header detected")
            return

        if size_bytes > mb_to_bytes(max_size_mb):
            size_mb = bytes_to_mb(size_bytes)
            logger.error(
                f"Response too large: {size_mb:.2f}MB exceeds limit of {max_size_mb}MB"
            )  # lgtm[py/clear-text-logging-sensitive-data] - URL omitted to avoid logging URLs
            raise ResponseTooLargeError(
                f"Response size ({size_mb:.2f}MB) exceeds maximum allowed size ({max_size_mb}MB). "
                f"This prevents memory exhaustion attacks."
            )

    def _download_with_size_limit(self, response: requests.Response, max_size_mb: int) -> float:
        """SECURITY: Download response content with a hard size limit.

        Enforces the limit even if the Content-Length header is missing or wrong.
        Sets response._content to the downloaded bytes.

        Returns:
            Downloaded size in MB

        Raises:
            ValueError: If the download exceeds the size limit
        """
        response._content = read_response_body(
            response, mb_to_bytes(max_size_mb),
            ResponseTooLargeError(f"Response exceeded {max_size_mb}MB during download."),
        )
        return bytes_to_mb(len(response._content))

    def _clear_failure_state(self, domain: str) -> None:
        """Remove domain from failure tracking after a successful fetch."""
        with self._failure_lock:
            transient = self.failed_domains.pop(domain, None)
            missing = self.permanent_failures.pop(domain, None)
        if transient is not None or missing is not None:
            logger.debug("Domain recovered from failure state")

    def _handle_connection_error(self, domain: str, error: Exception) -> None:
        """Record a connection failure, distinguishing definite DNS misses."""
        logger.error("✗ Connection error fetching URL")
        # Only a definite "this name does not exist" is permanent. Transient
        # resolver/network failures ("Temporary failure in name resolution",
        # "Network is unreachable" while offline) also mention resolve/
        # unreachable and used to block every domain tried until a restart;
        # they go through the normal temporary breaker.
        error_msg = str(error).lower()
        is_permanent = any(marker in error_msg for marker in _NONEXISTENT_HOST_MARKERS) and not any(
            marker in error_msg for marker in _TRANSIENT_NETWORK_MARKERS
        )
        self._record_failure(domain, is_permanent=is_permanent)

    def _handle_http_error(self, domain: str, error: requests.HTTPError) -> None:
        """Record an HTTP failure for the circuit breaker.

        Client errors such as 404/403 concern a single page, not the domain, so
        they do not trip the breaker; 429 and 5xx mark the domain temporarily.
        """
        logger.error("✗ HTTP error fetching URL")
        code = getattr(error.response, 'status_code', None)
        if code is not None and 400 <= code < 500 and code != 429:
            return
        self._record_failure(domain, is_permanent=False)

    def _handle_fetch_failure(self, domain: str, error: Exception) -> None:
        """Log a failed fetch and update the circuit breaker for its domain."""
        # Order matters: ConnectTimeout is both a Timeout and a ConnectionError.
        if isinstance(error, requests.Timeout):
            logger.error("✗ Timeout fetching URL")
            self._record_failure(domain, is_permanent=False)
        elif isinstance(error, (requests.ConnectionError, ConnectionError)):
            self._handle_connection_error(domain, error)
        elif isinstance(error, requests.HTTPError):
            self._handle_http_error(domain, error)
        elif isinstance(error, requests.RequestException):
            logger.error("Failed to fetch URL (%s)", type(error).__name__)
            self._record_failure(domain, is_permanent=False)
        else:
            sanitized_error = sanitize_exception_message(str(error))
            logger.error(f"✗ Unexpected error fetching URL: {sanitized_error}")  # lgtm[py/clear-text-logging-sensitive-data] - URL omitted from logs

    def _close_response_quietly(self, response: requests.Response | None) -> None:
        """Close the response (and any pinned session), logging close errors."""
        if response is None:
            return
        try:
            response.close()
        except requests.RequestException as close_error:
            logger.debug(f"Response close failed: {sanitize_exception_message(str(close_error))}")
        # Close the per-request transport session, if any.
        session = getattr(response, "_transport_session", None)
        if session is not None:
            try:
                session.close()
            except Exception as session_close_error:  # noqa: BLE001 - best-effort cleanup
                logger.debug(f"Session close failed: {sanitize_exception_message(str(session_close_error))}")

    def fetch(
        self,
        url: str,
        method: str = "GET",
        timeout: int = 10,
        max_size_mb: int = 50,
        allow_redirects: bool = True,
        max_redirects: int = 5,
        redirect_allowed: Callable[[str], bool] | None = None,
        **kwargs
    ) -> requests.Response | None:
        """
        Safely fetch a URL with all security features.

        Args:
            url: URL to fetch
            method: HTTP method
            timeout: Request timeout
            max_size_mb: Maximum response size in MB (default: 50MB, prevents DoS)
            redirect_allowed: Optional caller policy checked before contacting a redirect target
            **kwargs: Additional arguments for requests

        Returns:
            Response object or None if failed/blocked

        Raises:
            ValueError: If URL is blocked by security checks or response too large
        """
        # The robots callback and every redirect share this call's override.
        token = self._request_proxies.set(kwargs.pop("proxies", None))
        try:
            return self._fetch(
                url, method, timeout, max_size_mb, allow_redirects, max_redirects,
                redirect_allowed=redirect_allowed, **kwargs,
            )
        finally:
            self._request_proxies.reset(token)

    def _fetch(
        self, url: str, method: str, timeout: int, max_size_mb: int,
        allow_redirects: bool, max_redirects: int, **kwargs,
    ) -> requests.Response | None:
        domain, pinned_ip = self._enforce_pre_fetch_policies(url)

        headers = self._prepare_headers_and_proxy(url, kwargs)

        # Fetch with retry
        response = None
        try:
            logger.debug(f"Safe fetch: {method}")  # lgtm[py/clear-text-logging-sensitive-data] - URL not logged to avoid leaking info

            # Enable streaming to handle large responses safely
            kwargs['stream'] = True

            response = self._send_request(
                url, method, timeout, headers, allow_redirects, max_redirects,
                pinned_ip=pinned_ip, **kwargs
            )
            if response is None:
                logger.error("✗ No response received from fetch")
                return None

            if method.upper() == "HEAD" or response.status_code in (204, 205, 304):
                response._content = b""
                downloaded_mb = 0.0
            else:
                self._check_content_length_header(response, max_size_mb)
                downloaded_mb = self._download_with_size_limit(response, max_size_mb)

            logger.info(  # lgtm[py/clear-text-logging-sensitive-data] - URL omitted to avoid logging URLs
                f"✓ Successfully fetched (status={response.status_code}, {downloaded_mb:.2f}MB)"
            )

            # Success - remove from failed domains if present
            self._clear_failure_state(domain)
            return response

        except ValueError:
            # Security checks and the size limit report through ValueError
            logger.error("✗ Security validation failed")
            raise

        except requests.TooManyRedirects:
            logger.error("✗ Too many redirects")
            raise

        except Exception as e:
            self._handle_fetch_failure(domain, e)
            return None
        finally:
            self._close_response_quietly(response)

    def get(self, url: str, **kwargs) -> requests.Response | None:
        """
        Perform safe GET request.

        Args:
            url: URL to fetch
            **kwargs: Additional arguments

        Returns:
            Response or None
        """
        return self.fetch(url, method="GET", **kwargs)

    def post(self, url: str, **kwargs) -> requests.Response | None:
        """
        Perform safe POST request.

        Args:
            url: URL to fetch
            **kwargs: Additional arguments

        Returns:
            Response or None
        """
        return self.fetch(url, method="POST", **kwargs)

    def head(self, url: str, **kwargs) -> requests.Response | None:
        """
        Perform safe HEAD request.

        Args:
            url: URL to fetch
            **kwargs: Additional arguments

        Returns:
            Response or None
        """
        return self.fetch(url, method="HEAD", **kwargs)


# Global safe fetcher instance
_safe_fetcher = None


def get_safe_fetcher(**kwargs) -> SafeFetcher:
    """
    Get or create global safe fetcher instance.

    Args:
        **kwargs: Configuration options

    Returns:
        SafeFetcher instance
    """
    global _safe_fetcher
    if _safe_fetcher is None:
        _safe_fetcher = SafeFetcher(**kwargs)
    return _safe_fetcher


def safe_get(url: str, **kwargs) -> requests.Response | None:
    """
    Perform safe GET request with global fetcher.

    Args:
        url: URL to fetch
        **kwargs: Additional arguments

    Returns:
        Response or None
    """
    fetcher = get_safe_fetcher()
    return fetcher.get(url, **kwargs)


def configure_safe_fetcher(**kwargs):
    """
    Configure global safe fetcher.

    Args:
        **kwargs: Configuration options
    """
    global _safe_fetcher
    _safe_fetcher = SafeFetcher(**kwargs)
