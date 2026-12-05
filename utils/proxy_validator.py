"""Proxy validation and management for web requests."""
import ipaddress
import os
from urllib.parse import urlparse
from urllib.request import getproxies

import requests

from utils.logger import Logger

logger = Logger.get(__name__)

def _redact_proxy_url(proxy_url: str) -> str:
    """Redact credentials in proxy URLs for safe logging."""
    try:
        parsed = urlparse(proxy_url)
        if parsed.username or parsed.password:
            port = f":{parsed.port}" if parsed.port else ""
            return f"{parsed.scheme}://***:***@{parsed.hostname}{port}"
        return proxy_url
    except Exception:
        return "[invalid proxy url]"


class ProxyValidator:
    """Validate and manage proxy configurations."""

    def __init__(self):
        """Initialize proxy validator."""
        self.proxies: dict[str, str | None] = {}
        self.validated = False

    @classmethod
    def load_from_env(cls) -> "ProxyValidator":
        """
        Load proxy configuration from environment variables.

        Environment variables:
            HTTP_PROXY: HTTP proxy URL
            HTTPS_PROXY: HTTPS proxy URL
            NO_PROXY: Comma-separated list of hosts to bypass proxy

        Returns:
            ProxyValidator instance
        """
        validator = cls()
        environment = getproxies()
        validator.proxies = {
            scheme: environment.get(scheme) or environment.get("all")
            for scheme in ("http", "https")
        }
        return validator

    def validate_proxies(self, test_urls: list[str] | None = None) -> dict[str, bool]:
        """
        Validate proxy connections.

        Args:
            test_urls: List of URLs to test proxy with (defaults to common test URLs)

        Returns:
            Dictionary with proxy types and validation status
        """
        if test_urls is None:
            test_urls = [
                "https://www.google.com",
                "https://www.cloudflare.com"
            ]

        results = {}

        for proxy_type, proxy_url in self.proxies.items():
            if not proxy_url:
                results[proxy_type] = True  # No proxy configured is valid
                continue

            try:
                # Test proxy with a simple request
                logger.info(f"Testing {proxy_type} proxy: {_redact_proxy_url(proxy_url)}")

                # requests picks the proxy by the target URL's scheme, so test
                # each proxy against a URL of its own scheme; otherwise the
                # request goes direct and a broken proxy looks valid.
                proxies = {proxy_type: proxy_url}
                test_url = test_urls[0]
                if proxy_type in ("http", "https"):
                    test_url = f"{proxy_type}://{test_url.split('://', 1)[-1]}"
                response = requests.get(
                    test_url,
                    proxies=proxies,
                    timeout=10,
                    headers={"User-Agent": "CrawlLama/1.0 Proxy-Validator"}
                )

                if response.status_code < 500:
                    results[proxy_type] = True
                    logger.info(f"✓ {proxy_type} proxy is valid")
                else:
                    results[proxy_type] = False
                    logger.warning(f"✗ {proxy_type} proxy returned {response.status_code}")

            except requests.exceptions.ProxyError:
                results[proxy_type] = False
                # SECURITY: the exception text can embed the full proxy URL
                # (with user:password). Log only the redacted URL + error type.
                logger.error(f"✗ {proxy_type} proxy error for {_redact_proxy_url(proxy_url)}")

            except requests.exceptions.Timeout:
                results[proxy_type] = False
                logger.error(f"✗ {proxy_type} proxy timeout")

            except Exception as e:
                results[proxy_type] = False
                logger.error(
                    f"✗ {proxy_type} proxy validation failed for "
                    f"{_redact_proxy_url(proxy_url)} ({type(e).__name__})"
                )

        self.validated = True
        return results

    def get_proxies(self) -> dict[str, str | None]:
        """
        Get proxy configuration for requests.

        Returns:
            Dictionary with proxy configuration
        """
        # Filter out None values
        return {k: v for k, v in self.proxies.items() if v is not None}

    def is_configured(self) -> bool:
        """
        Check if any proxy is configured.

        Returns:
            True if at least one proxy is configured
        """
        return any(self.proxies.values())

    @staticmethod
    def parse_proxy_url(proxy_url: str) -> dict[str, str]:
        """
        Parse proxy URL and extract components.

        Args:
            proxy_url: Proxy URL (e.g., "http://user:pass@proxy.com:8080")

        Returns:
            Dictionary with proxy components
        """
        parsed = urlparse(proxy_url)
        return {
            "scheme": parsed.scheme,
            "hostname": parsed.hostname,
            "port": parsed.port,
            "username": parsed.username,
            "password": parsed.password
        }

    def get_no_proxy_list(self) -> list[str]:
        """
        Get list of hosts that should bypass proxy.

        Returns:
            List of hostnames/patterns
        """
        no_proxy = os.getenv("NO_PROXY") or os.getenv("no_proxy") or ""
        return [host.strip() for host in no_proxy.split(",") if host.strip()]

    def should_use_proxy(self, url: str) -> bool:
        """
        Check if a URL should use proxy.

        Args:
            url: URL to check

        Returns:
            True if proxy should be used
        """
        if not self.is_configured():
            return False

        parsed = urlparse(url)
        hostname = parsed.hostname

        if not hostname:
            return False

        # Same rules requests/curl apply to their own env proxies: suffix
        # match also without leading dot ("example.com" covers
        # api.example.com), "*", CIDR ranges, host:port, NO_PROXY or no_proxy.
        no_proxy_entries = self.get_no_proxy_list()
        port = parsed.port if parsed.port is not None else {"http": 80, "https": 443}.get(parsed.scheme)
        if _ipv6_in_no_proxy(hostname, no_proxy_entries, port):
            return False
        no_proxy = ",".join(no_proxy_entries)
        return not requests.utils.should_bypass_proxies(url, no_proxy=no_proxy or None)


def _ipv6_in_no_proxy(hostname: str, entries: list[str], port: int | None = None) -> bool:
    """True if an IPv6 *hostname* matches a NO_PROXY address or CIDR.

    requests only matches IPv4 literals against CIDR entries, so "::1",
    "[::1]" or "fd00::/8" never bypassed the proxy for an IPv6 target.
    """
    try:
        address = ipaddress.ip_address(hostname.strip("[]"))
    except ValueError:
        return False
    if address.version != 6:
        return False
    for entry in entries:
        entry = entry.strip()
        if entry.startswith("["):  # "[::1]" or "[::1]:8080"
            entry, closing, suffix = entry[1:].partition("]")
            if not closing or (suffix and suffix != f":{port}"):
                continue
        try:
            if address in ipaddress.ip_network(entry, strict=False):
                return True
        except ValueError:
            continue
    return False


def get_proxy_config() -> dict[str, str | None]:
    """
    Get validated proxy configuration.

    Returns:
        Dictionary with proxy configuration
    """
    validator = ProxyValidator.load_from_env()

    if validator.is_configured():
        results = validator.validate_proxies()
        if all(results.values()):
            logger.info("All proxies validated successfully")
            return validator.get_proxies()
        else:
            logger.warning("Some proxies failed validation, proceeding without proxy")
            return {}

    return {}
