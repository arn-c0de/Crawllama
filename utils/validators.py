"""Security validators: URL / SSRF validation with DNS-rebinding protection.

Input and log sanitization lives in :mod:`utils.sanitize`; its names are
re-exported here so ``from utils.validators import sanitize_query`` etc.
keep working.
"""
import ipaddress
import logging
import socket
import time
from concurrent.futures import ThreadPoolExecutor
from concurrent.futures import TimeoutError as FutureTimeoutError
from urllib.parse import urlparse

import idna

from utils.singleton import lazy_singleton

logger = logging.getLogger("crawllama")

# The system resolver repeats a lost packet after 5 s. A shorter limit reports
# healthy hosts as blocked.
DNS_TIMEOUT = 6.0

# Shared worker pool for DNS lookups with timeout. A per-call pool would not
# only be wasteful (URL validation runs on every fetch, twice with the
# rebinding re-check) — its `with` block also joins the worker on exit, so a
# hung getaddrinfo would block the caller despite the future timeout.
# A hung lookup keeps its worker for seconds after the caller gave up, so the
# pool needs spare workers or lookups of healthy hosts time out in the queue.
@lazy_singleton
def _get_dns_executor() -> ThreadPoolExecutor:
    """Lazily create the shared DNS resolution worker pool."""
    return ThreadPoolExecutor(max_workers=16, thread_name_prefix="ssrf-dns")

# Allowed URL schemes
ALLOWED_SCHEMES = ["http", "https"]

# Hostnames blocked outright before DNS resolution (SSRF protection)
BLOCKED_HOSTNAMES = ("localhost", "broadcasthost")

# Special IP ranges blocked BEFORE the general category checks (SSRF protection).
# Each entry is (network, block reason).
BLOCKED_IPV4_NETWORKS = (
    # 169.254.0.0/16 (link-local, AWS metadata)
    (ipaddress.IPv4Network("169.254.0.0/16"), "Blocked AWS metadata IP"),
    # 0.0.0.0/8 (current network)
    (ipaddress.IPv4Network("0.0.0.0/8"), "Blocked current network IP"),
    # 192.0.0.0/24 (IETF protocol assignments)
    (ipaddress.IPv4Network("192.0.0.0/24"), "Blocked IETF protocol IP"),
    # 100.64.0.0/10 (carrier-grade NAT / shared address space). Not covered by
    # ip.is_private, but internal: Alibaba Cloud's metadata service lives at
    # 100.100.100.200 and many clouds/VPNs (e.g. Tailscale) route this range.
    (ipaddress.IPv4Network("100.64.0.0/10"), "Blocked shared address space IP"),
)
BLOCKED_IPV6_NETWORKS = (
    # fc00::/7 (unique local)
    (ipaddress.IPv6Network("fc00::/7"), "Blocked unique local IPv6"),
    # fec0::/10 (deprecated site-local, still routed internally on some networks)
    (ipaddress.IPv6Network("fec0::/10"), "Blocked site-local IPv6"),
    # Translation and tunneling can route to IPv4 addresses the crawler blocks.
    (ipaddress.IPv6Network("64:ff9b::/96"), "Blocked NAT64 IPv6"),
    (ipaddress.IPv6Network("64:ff9b:1::/48"), "Blocked local-use NAT64 IPv6"),
    (ipaddress.IPv6Network("2001::/32"), "Blocked Teredo IPv6"),
    (ipaddress.IPv6Network("2002::/16"), "Blocked 6to4 IPv6"),
)

# General address categories checked after the special networks above, in this
# order. Each entry is (ipaddress attribute, label used in the block reason).
_BLOCKED_IP_CATEGORIES = (
    ("is_loopback", "loopback"),
    ("is_link_local", "link-local"),
    ("is_unspecified", "unspecified"),
    ("is_private", "private"),
    ("is_multicast", "multicast"),
    ("is_reserved", "reserved"),
)


def is_safe_url(url: str, allowed_domains: list[str] | None = None) -> bool:
    """
    Validate URL for security (SSRF protection).

    Delegates to :func:`validate_url_ssrf_safe` so this convenience wrapper has
    the same coverage (resolves DNS and blocks loopback, private, link-local,
    cloud-metadata 169.254.169.254, reserved, multicast and IPv6 ranges). The
    fast path here skips the 100ms DNS-rebinding re-check; callers needing that
    guard should call :func:`validate_url_ssrf_safe` directly.

    Args:
        url: URL to validate
        allowed_domains: Optional whitelist of allowed domains

    Returns:
        True if URL is safe, False otherwise
    """
    is_safe, _error = validate_url_ssrf_safe(
        url,
        allowed_domains=allowed_domains,
        check_dns_rebinding=False,
    )
    return is_safe


def is_loopback_host(host: str) -> bool:
    """Whether *host* is ``localhost`` or a loopback address (no DNS lookup)."""
    if host == "localhost":
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


def url_host(url: str) -> str:
    """Lower-cased host of *url* without port, userinfo or trailing dot ("" if none)."""
    try:
        return (urlparse(url).hostname or "").lower().rstrip(".")
    except (TypeError, ValueError, AttributeError):
        return ""


def host_matches_domain(host: str, domain: str) -> bool:
    """True if *host* is *domain* or one of its subdomains (label boundary respected).

    ``api.example.com`` matches ``example.com``; ``evil-example.com`` does not.
    Both sides are compared case-insensitively without a trailing dot.
    """
    host = (host or "").lower().rstrip(".")
    domain = (domain or "").lower().rstrip(".")
    if not host or not domain:
        return False
    return host == domain or host.endswith("." + domain)


def _hostname_in_allowlist(hostname: str, allowed_domains: list[str]) -> bool:
    """
    Check if hostname matches any allowed domain, respecting subdomain boundaries.

    Allows:
    - exact match (example.com)
    - subdomains (api.example.com)
    Blocks:
    - suffix tricks (evil-example.com for example.com)
    """
    return any(host_matches_domain(hostname, domain) for domain in allowed_domains)


def validate_url_ssrf_safe(
    url: str, 
    allowed_domains: list[str] | None = None,
    check_dns_rebinding: bool = True,
    dns_timeout: float = DNS_TIMEOUT
) -> tuple[bool, str | None]:
    """
    Enhanced SSRF protection with DNS rebinding detection.
    
    Performs comprehensive validation to prevent Server-Side Request Forgery attacks:
    1. Validates URL scheme (only http/https allowed)
    2. Resolves hostname to IP addresses
    3. Checks all resolved IPs against dangerous ranges
    4. Optionally performs DNS rebinding detection (double-check with delay)
    
    Args:
        url: URL to validate
        allowed_domains: Optional list of allowed domains (e.g., ['example.com'])
        check_dns_rebinding: If True, performs DNS rebinding detection (100ms delay)
        
    Returns:
        Tuple of (is_safe: bool, error_message: Optional[str])
        - (True, None) if URL is safe
        - (False, "error reason") if URL is dangerous
        
    Example:
        >>> is_safe, error = validate_url_ssrf_safe("http://example.com/api")
        >>> if not is_safe:
        ...     raise SecurityError(f"SSRF detected: {error}")
    """
    is_safe, error, _pinned_ip = _validate_url_ssrf_core(
        url, allowed_domains, check_dns_rebinding, dns_timeout
    )
    return is_safe, error


def validate_url_ssrf_safe_pinned(
    url: str,
    allowed_domains: list[str] | None = None,
    check_dns_rebinding: bool = True,
    dns_timeout: float = DNS_TIMEOUT,
    *,
    require_ip_literal: bool = False,
) -> tuple[bool, str | None, str | None]:
    """
    Like :func:`validate_url_ssrf_safe`, but also returns the validated IP to
    pin the connection to.

    Returns:
        Tuple of (is_safe, error_message, pinned_ip). ``pinned_ip`` is the
        validated address the caller MUST connect to (preventing DNS rebinding
        between validation and fetch). It is ``None`` when validation fails or
        in Tor mode (where the hostname is resolved remotely at the Tor exit and
        local pinning is neither possible nor desirable).
    """
    return _validate_url_ssrf_core(
        url, allowed_domains, check_dns_rebinding, dns_timeout, require_ip_literal=require_ip_literal,
    )


def ascii_hostname(host: str) -> str:
    """Use the same IDNA encoding as Requests for DNS and transport."""
    return host.lower() if host.isascii() else idna.encode(host, uts46=True).decode("ascii")


def _validate_url_ssrf_core(
    url: str,
    allowed_domains: list[str] | None,
    check_dns_rebinding: bool,
    dns_timeout: float,
    *,
    require_ip_literal: bool = False,
) -> tuple[bool, str | None, str | None]:
    """Shared SSRF-validation body; returns (is_safe, error, pinned_ip)."""
    try:
        if any(ord(c) < 32 or ord(c) == 127 for c in url):
            return False, "Invalid control character in URL", None
        parsed = urlparse(url)
        if "\\" in parsed.netloc:
            return False, "Invalid backslash in URL authority", None

        # Only allow http/https
        if parsed.scheme not in ALLOWED_SCHEMES:
            return False, f"Blocked non-HTTP(S) scheme: {parsed.scheme}", None

        hostname = parsed.hostname
        if not hostname:
            return False, "Invalid URL: no hostname", None

        hostname = ascii_hostname(hostname)

        # Check allowed domains first (fail fast)
        if allowed_domains and not _hostname_in_allowlist(
            hostname, [ascii_hostname(d) for d in allowed_domains]
        ):
            return False, f"Domain '{hostname}' not in allowlist", None

        # Tor mode: hostnames resolve remotely at the Tor exit (socks5h), so
        # resolving them here would leak every target hostname to the local
        # DNS resolver. Validate IP literals directly; hostname targets are
        # safe because Tor exits cannot reach this host's local network. No
        # local IP to pin in this mode.
        from utils.tor_mode import is_tor_enabled
        if is_tor_enabled():
            is_safe, error = _validate_without_local_dns(hostname)
            return is_safe, error, None

        if require_ip_literal:
            try:
                address = str(ipaddress.ip_address(hostname))
            except ValueError:
                return False, "Proxy crawling by hostname requires verified Tor mode", None
            error = _get_ip_block_reason(address, hostname)
            return (False, error, None) if error else (True, None, address)

        # Resolve DNS and validate IPs (first check)
        is_safe, error, pinned_ip = _validate_hostname_ips(hostname, dns_timeout=dns_timeout)
        if not is_safe:
            return False, error, None

        # DNS rebinding detection: wait 100ms and check again
        if check_dns_rebinding:
            time.sleep(0.1)  # 100ms delay
            is_safe_second, error_second, _ip2 = _validate_hostname_ips(hostname, dns_timeout=dns_timeout)
            if not is_safe_second:
                return False, f"DNS rebinding detected: {error_second}", None

        return True, None, pinned_ip

    except Exception as error:
        # SECURITY: Avoid logging exception details that may contain sensitive URLs
        logger.error("URL validation error (%s)", type(error).__name__)
        return False, "Validation error: URL check failed", None


def _resolve_hostname_with_timeout(hostname: str, dns_timeout: float) -> list:
    """
    Resolve hostname via getaddrinfo in a worker thread, enforcing a timeout.

    Returns:
        List of (family, type, proto, canonname, sockaddr) tuples

    Raises:
        FutureTimeoutError: If DNS resolution exceeds dns_timeout
        socket.gaierror / OSError: If DNS resolution fails
    """
    future = _get_dns_executor().submit(
        socket.getaddrinfo, hostname, None, socket.AF_UNSPEC, socket.SOCK_STREAM
    )
    try:
        return future.result(timeout=dns_timeout)
    finally:
        future.cancel()  # drops a lookup that is still queued


def _get_ip_block_reason(ip_str: str, hostname: str) -> str | None:
    """
    Check a single resolved IP against all dangerous ranges (SSRF protection).

    Returns:
        Block reason string if the IP is dangerous or unparseable, None if safe
    """
    try:
        ip = ipaddress.ip_address(ip_str)
    except ValueError as ve:
        logger.warning(f"Could not parse IP {ip_str}: {ve}")
        return f"Invalid IP address: {ip_str}"

    # Apply the full IPv4 policy to mapped addresses on every Python version.
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped is not None:
        ip = ip.ipv4_mapped

    # Check specific ranges BEFORE general categories
    special_networks = (
        BLOCKED_IPV4_NETWORKS if isinstance(ip, ipaddress.IPv4Address) else BLOCKED_IPV6_NETWORKS
    )
    for network, reason in special_networks:
        if ip in network:
            return f"{reason}: {ip_str}"

    # Block dangerous IP ranges (general categories)
    for attribute, label in _BLOCKED_IP_CATEGORIES:
        if getattr(ip, attribute):
            return f"Blocked {label} IP: {ip_str} (resolves from {hostname})"
    # Catch-all: anything IANA does not list as globally reachable (special-
    # purpose ranges the explicit checks above may miss) is not a valid
    # crawl target.
    if not ip.is_global:
        return f"Blocked non-global IP: {ip_str} (resolves from {hostname})"

    return None


def resolve_public_addresses(hostname: str, dns_timeout: float = DNS_TIMEOUT) -> list[str] | None:
    """Resolve *hostname* for callers that only report on public hosts.

    Returns the addresses when every one is public, ``[]`` when the name does
    not resolve, and None when it is blocked or any address is non-public
    (the caller must then report nothing about it: no internal-zone oracle).
    """
    hostname = ascii_hostname(hostname.rstrip("."))
    if hostname in BLOCKED_HOSTNAMES:
        return None
    try:
        addr_infos = _resolve_hostname_with_timeout(hostname, dns_timeout)
    except (FutureTimeoutError, OSError):
        return []
    addresses = list(dict.fromkeys(info[4][0] for info in addr_infos))
    if any(_get_ip_block_reason(ip, hostname) for ip in addresses):
        return None
    return addresses


def ip_block_reason(ip_str: str, hostname: str = "") -> str | None:
    """Why *ip_str* is not a public address (SSRF policy), or None if it is.

    The same policy the fetcher applies, for callers that resolve or connect
    on their own (e.g. OSINT DNS lookups and port checks).
    """
    return _get_ip_block_reason(ip_str, hostname or ip_str)


def _validate_without_local_dns(hostname: str) -> tuple[bool, str | None]:
    """
    SSRF validation for Tor mode: no local DNS resolution.

    Blocks known-dangerous hostnames and IP-literal targets in dangerous
    ranges. Non-literal hostnames pass: they are resolved at the Tor exit,
    which cannot route into this host's local network.

    Returns:
        Tuple of (is_safe: bool, error_message: Optional[str])
    """
    if hostname.lower() in BLOCKED_HOSTNAMES:
        return False, f"Blocked localhost name: {hostname}"

    try:
        ipaddress.ip_address(hostname)
    except ValueError:
        return True, None  # Hostname, not an IP literal: resolved at the Tor exit

    block_reason = _get_ip_block_reason(hostname, hostname)
    if block_reason:
        return False, block_reason
    return True, None


def _validate_hostname_ips(
    hostname: str, dns_timeout: float = DNS_TIMEOUT
) -> tuple[bool, str | None, str | None]:
    """
    Internal helper: Resolve hostname and validate all IPs are safe.

    Args:
        hostname: Hostname to resolve

    Returns:
        Tuple of (is_safe, error_message, safe_ip). ``safe_ip`` is the first
        validated IP literal — callers should connect to exactly this address
        (IP pinning) so the connection cannot be re-resolved to a different IP
        between validation and fetch (DNS rebinding).
    """
    # Block common localhost names
    if hostname.lower() in BLOCKED_HOSTNAMES:
        return False, f"Blocked localhost name: {hostname}", None

    # Resolve hostname to IP addresses (with timeout)
    try:
        try:
            addr_infos = _resolve_hostname_with_timeout(hostname, dns_timeout)
        except FutureTimeoutError:
            return False, f"DNS resolution timed out for {hostname}", None

        if not addr_infos:
            return False, f"DNS resolution failed: no addresses for {hostname}", None

        # Check every resolved IP address; remember the first safe one to pin
        safe_ip: str | None = None
        for _family, _, _, _, sockaddr in addr_infos:
            ip_str = sockaddr[0]  # Extract IP from sockaddr tuple
            block_reason = _get_ip_block_reason(ip_str, hostname)
            if block_reason:
                return False, block_reason, None
            if safe_ip is None:
                safe_ip = ip_str

        # All IPs are safe
        return True, None, safe_ip

    except socket.gaierror:
        # DNS resolution failed
        logger.warning("DNS resolution failed")
        return False, "DNS resolution failed", None
    except OSError:
        logger.error("OS error during DNS resolution")
        return False, "Network error: DNS resolution failed", None


# Re-exported for backwards compatibility (moved to utils.sanitize)
from utils.sanitize import (  # noqa: E402,F401
    sanitize_exception_message,
    sanitize_filename,
    sanitize_for_log_injection,
    sanitize_for_logging,
    sanitize_query,
    sanitize_url_for_logging,
    validate_query,
)
