"""Shared helpers for the OSINT modules.

Small utilities that several intel modules (and the OSINT tool) would otherwise
re-implement. Keep this lean: only things genuinely used in more than one place.
"""

import logging
import re
import socket
from collections.abc import Sequence

from utils.async_utils import run_async
from utils.proxy_validator import ProxyValidator
from utils.tor_mode import is_tor_enabled

__all__ = [
    "DEFAULT_BROWSER_HEADERS",
    "DEFAULT_USER_AGENTS",
    "DNS_ATTEMPT_TIMEOUT",
    "DNS_TIMEOUT",
    "EMAIL_SYNTAX_RE",
    "IPWHOIS_URL",
    "classify_severity",
    "ip_api_geo",
    "reverse_dns",
    "tor_blocks_local_lookup",
    "run_async",
    "section_header",
    "weighted_confidence",
]

logger = logging.getLogger("crawllama")

# Browser-like client identity shared by the OSINT scrapers (ip_intel,
# social_intel) so the lists cannot drift apart again.
DEFAULT_USER_AGENTS = [
    'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36',
    'Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36',
    'Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36',
]

DEFAULT_BROWSER_HEADERS = {
    'Accept': 'text/html,application/xhtml+xml,application/xml;q=0.9,image/webp,*/*;q=0.8',
    'Accept-Language': 'en-US,en;q=0.5',
    'Accept-Encoding': 'gzip, deflate',
    'Connection': 'keep-alive',
    'Upgrade-Insecure-Requests': '1',
}

# A whole string that is one e-mail address (utils.patterns.EMAIL_RE finds
# addresses inside free text instead).
EMAIL_SYNTAX_RE = re.compile(r'^[a-zA-Z0-9._%+-]+@[a-zA-Z0-9.-]+\.[a-zA-Z]{2,}$')


# Seconds a local DNS lookup may take in total. The system resolver repeats a
# lost packet after 5 s, so the limit has to be longer.
DNS_TIMEOUT = 6.0
# Seconds dnspython waits for one reply before it asks again. With the total as
# limit, a single lost packet would fail the whole lookup.
DNS_ATTEMPT_TIMEOUT = 2.0

IPWHOIS_URL = "https://ipwho.is/{ip}"

# Field mapping for previously collected ip-api.com results.
_IP_API_GEO_FIELDS = {
    'country': 'country',
    'country_code': 'countryCode',
    'region': 'regionName',
    'city': 'city',
    'latitude': 'lat',
    'longitude': 'lon',
    'timezone': 'timezone',
    'isp': 'isp',
}


def ip_api_geo(data: dict, *, org_key: str = 'org', as_key: str = 'as') -> dict:
    """Map an ip-api.com JSON response onto our geolocation keys.

    ``org_key``/``as_key`` name the output keys for the ``org``/``as`` fields,
    which the callers label differently.
    """
    geo = {key: data.get(field) for key, field in _IP_API_GEO_FIELDS.items()}
    geo[org_key] = data.get('org')
    geo[as_key] = data.get('as')
    return geo


def ipwhois_network(data: dict) -> dict:
    """Return network fields shared by the IP and domain reports."""
    connection = data.get("connection")
    timezone = data.get("timezone")
    connection = connection if isinstance(connection, dict) else {}
    return {
        "isp": connection.get("isp"),
        "org": connection.get("org"),
        "as": connection.get("asn"),
        "timezone": timezone.get("id") if isinstance(timezone, dict) else timezone,
    }


def tor_blocks_local_lookup(operation: str) -> bool:
    """Return True when an outgoing proxy forbids a local DNS/socket operation.

    Local resolver queries and raw sockets bypass the SOCKS proxy and would leak
    the investigated target. Every such entry point checks this one guard so
    the leak policy lives in a single place.
    """
    if is_tor_enabled() or ProxyValidator.load_from_env().is_configured():
        logger.debug("Outbound proxy configured: skipping %s", operation)
        return True
    return False


def reverse_dns(ip: str) -> tuple[str, list[str]] | None:
    """Reverse-DNS an IP; return (hostname, aliases) or None.

    Skipped with an outbound proxy: the lookup goes to the local resolver directly and
    would leak the investigated IP. Shared by domain_intel and ip_intel.
    """
    if tor_blocks_local_lookup("local reverse DNS lookup"):
        return None
    try:
        hostname, aliases, _addresses = socket.gethostbyaddr(ip)
    except OSError as e:  # herror / gaierror / timeout
        logger.debug("No reverse DNS (%s)", type(e).__name__)
        return None
    return hostname, aliases


def weighted_confidence(signals: list[tuple[object, float]]) -> float:
    """Sum the weights of all truthy signals, capped at 1.0.

    Shared by the intel modules' confidence scores: each module only declares
    its (condition, weight) table instead of re-implementing the sum.
    """
    return min(sum((weight for condition, weight in signals if condition), 0.0), 1.0)


def classify_severity(
    counts: Sequence[float],
    ladder: Sequence[tuple[Sequence[float], str]],
    default: str = 'critical',
) -> str:
    """Return the label of the first ladder rung that all *counts* fit under.

    Each rung is ``(limits, label)`` with one inclusive upper limit per count;
    *default* applies when the counts exceed every rung.
    """
    for limits, label in ladder:
        if all(count <= limit for count, limit in zip(counts, limits, strict=True)):
            return label
    return default


def section_header(title: str, width: int) -> list[str]:
    """Report lines for a section title framed by two ``=`` rules."""
    rule = '=' * width
    return [rule, title, rule]
