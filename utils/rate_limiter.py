"""Rate limiting and robots.txt compliance for web requests."""
import time
from collections.abc import Callable
from threading import Lock
from urllib.parse import urlparse
from urllib.robotparser import RobotFileParser

import requests

from utils.logger import Logger
from utils.validators import sanitize_exception_message

logger = Logger.get(__name__)

# robots.txt files beyond this size are not downloaded
ROBOTS_MAX_SIZE_MB = 0.5


class RateLimiter:
    """Rate limiter with per-domain tracking."""

    def __init__(self, requests_per_second: float = 1.0):
        """
        Initialize rate limiter.

        Args:
            requests_per_second: Maximum requests per second per domain
        """
        self.requests_per_second = requests_per_second
        self.min_interval = 1.0 / requests_per_second
        self.last_request_time: dict[str, float] = {}
        self.lock = Lock()

    def wait(self, domain: str, min_interval: float | None = None):
        """
        Wait if necessary to respect rate limit.

        Args:
            domain: Domain to check
            min_interval: Longer per-domain spacing (e.g. a robots.txt
                Crawl-delay); the configured rate still applies as a floor.
        """
        interval = self.min_interval if min_interval is None else max(self.min_interval, min_interval)
        # Reserve this domain's next slot under the lock, but sleep outside it:
        # sleeping while holding the single lock serialized ALL domains.
        with self.lock:
            now = time.time()
            last_time = self.last_request_time.get(domain, 0)
            slot = max(now, last_time + interval)
            self.last_request_time[domain] = slot

        sleep_time = slot - now
        if sleep_time > 0:
            logger.debug(f"Rate limiting {domain}: sleeping {sleep_time:.2f}s")
            time.sleep(sleep_time)

    def get_domain(self, url: str) -> str:
        """
        Extract domain from URL.

        Args:
            url: Full URL

        Returns:
            Domain name
        """
        parsed = urlparse(url)
        return parsed.netloc

    def can_request(self, url: str) -> bool:
        """
        Check if request can be made now without waiting.

        Args:
            url: URL to check

        Returns:
            True if request can be made immediately
        """
        domain = self.get_domain(url)
        with self.lock:
            now = time.time()
            last_time = self.last_request_time.get(domain, 0)
            time_since_last = now - last_time
            return time_since_last >= self.min_interval

    def reset(self, domain: str | None = None):
        """
        Reset rate limiting for domain or all domains.

        Args:
            domain: Domain to reset (or None for all)
        """
        with self.lock:
            if domain:
                self.last_request_time.pop(domain, None)
                logger.debug(f"Reset rate limit for {domain}")
            else:
                self.last_request_time.clear()
                logger.debug("Reset all rate limits")


class RobotsChecker:
    """Check robots.txt compliance for web scraping."""

    def __init__(
        self,
        user_agent: str = "CrawlLama/1.0",
        fetch: Callable[[str], requests.Response | None] | None = None,
    ):
        """
        Initialize robots.txt checker.

        Args:
            user_agent: User agent string
        """
        self.user_agent = user_agent
        self.fetch = fetch or self._fetch_with_defaults
        self.parsers: dict[str, RobotFileParser] = {}
        self.cache_ttl = 3600  # 1 hour
        self.last_fetch: dict[str, float] = {}
        self.lock = Lock()

    def _get_robots_url(self, url: str) -> str:
        """
        Get robots.txt URL for a given URL.

        Args:
            url: Full URL

        Returns:
            robots.txt URL
        """
        parsed = urlparse(url)
        return f"{parsed.scheme}://{parsed.netloc}/robots.txt"

    def _fetch_robots(self, robots_url: str) -> RobotFileParser:
        """
        Fetch and parse robots.txt.

        Args:
            robots_url: URL to robots.txt

        Returns:
            RobotFileParser instance
        """
        parser = RobotFileParser()
        parser.set_url(robots_url)

        try:
            response = self.fetch(robots_url)
            if response is None or 300 <= response.status_code < 400:
                raise ValueError("No usable robots.txt response")
            # Same semantics as urllib.robotparser: 401/403 forbid everything,
            # any other 4xx (e.g. 404 "no robots.txt") allows everything, and
            # 5xx/network errors fail closed below.
            if response.status_code in (401, 403):
                parser.disallow_all = True
            elif 400 <= response.status_code < 500:
                parser.allow_all = True
            else:
                response.raise_for_status()
                parser.parse(response.text.splitlines())
            logger.info(f"✓ Fetched robots.txt for {robots_url}")

        except Exception as e:
            sanitized = sanitize_exception_message(str(e))
            logger.warning(f"Failed to fetch robots.txt for {robots_url}: {sanitized}")
            # RobotFileParser exposes disallow_all as a boolean attribute, not a callable.
            parser.disallow_all = True
            parser.allow_all = False

        self.parsers[robots_url] = parser
        self.last_fetch[robots_url] = time.time()
        return parser

    def _fetch_with_defaults(self, url: str) -> requests.Response | None:
        from utils.safe_fetch import SafeFetcher

        fetcher = SafeFetcher(use_robots=False, use_rate_limiting=False, user_agent=self.user_agent)
        return fetcher.get(url, max_size_mb=ROBOTS_MAX_SIZE_MB, allow_client_errors=True)

    def can_fetch(self, url: str) -> bool:
        """
        Check if URL can be fetched according to robots.txt.

        Args:
            url: URL to check

        Returns:
            True if URL can be fetched
        """
        robots_url = self._get_robots_url(url)

        with self.lock:
            # Check cache
            now = time.time()
            if robots_url in self.parsers:
                last_fetch = self.last_fetch.get(robots_url, 0)
                if now - last_fetch < self.cache_ttl:
                    parser = self.parsers[robots_url]
                    can_fetch = parser.can_fetch(self.user_agent, url)
                    logger.debug(f"robots.txt check for {url}: {can_fetch}")
                    return can_fetch

            # Fetch new robots.txt
            parser = self._fetch_robots(robots_url)
            can_fetch = parser.can_fetch(self.user_agent, url)
            logger.debug(f"robots.txt check for {url}: {can_fetch}")
            return can_fetch

    def get_crawl_delay(self, url: str) -> float | None:
        """
        Get crawl delay from robots.txt.

        Args:
            url: URL to check

        Returns:
            Crawl delay in seconds or None
        """
        robots_url = self._get_robots_url(url)

        with self.lock:
            parser = self.parsers.get(robots_url)
            if parser is None or time.time() - self.last_fetch[robots_url] >= self.cache_ttl:
                parser = self._fetch_robots(robots_url)
            delay = parser.crawl_delay(self.user_agent)
            return float(delay) if delay else None

    def clear_cache(self, domain: str | None = None):
        """
        Clear robots.txt cache.

        Args:
            domain: Domain to clear (or None for all)
        """
        with self.lock:
            if domain:
                for url in list(self.parsers):
                    if urlparse(url).netloc == domain:
                        self.parsers.pop(url)
                        self.last_fetch.pop(url)
                logger.debug(f"Cleared robots.txt cache for {domain}")
            else:
                self.parsers.clear()
                self.last_fetch.clear()
                logger.debug("Cleared all robots.txt cache")


class RequestThrottler:
    """Combined rate limiting and robots.txt checking."""

    #: Upper bound for a robots.txt Crawl-delay: the value comes from the
    #: remote site, and "Crawl-delay: 86400" must not stall a worker for a day.
    MAX_CRAWL_DELAY = 30.0

    def __init__(
        self,
        requests_per_second: float = 1.0,
        user_agent: str = "CrawlLama/1.0",
        respect_robots: bool = True,
        robots_fetch: Callable[[str], requests.Response | None] | None = None,
    ):
        """
        Initialize request throttler.

        Args:
            requests_per_second: Maximum requests per second
            user_agent: User agent string
            respect_robots: Whether to check robots.txt
        """
        self.rate_limiter = RateLimiter(requests_per_second)
        self.robots_checker = RobotsChecker(user_agent, fetch=robots_fetch)
        self.respect_robots = respect_robots

    def can_fetch(self, url: str) -> bool:
        """
        Check if URL can be fetched.

        Args:
            url: URL to check

        Returns:
            True if allowed by robots.txt
        """
        if not self.respect_robots:
            return True

        return self.robots_checker.can_fetch(url)

    def wait_if_needed(self, url: str):
        """
        Wait if necessary for rate limiting.

        Args:
            url: URL to fetch
        """
        domain = self.rate_limiter.get_domain(url)

        # A robots.txt Crawl-delay is the minimum spacing between requests to
        # the domain, not a fixed sleep before each one.
        crawl_delay = None
        if self.respect_robots:
            crawl_delay = self.robots_checker.get_crawl_delay(url)
            if crawl_delay:
                crawl_delay = min(crawl_delay, self.MAX_CRAWL_DELAY)
                logger.debug(f"Using crawl delay from robots.txt: {crawl_delay}s")

        self.rate_limiter.wait(domain, min_interval=crawl_delay)

    def throttled_request(
        self,
        url: str,
        method: str = "GET",
        **kwargs
    ) -> requests.Response:
        """
        Make a throttled HTTP request.

        Args:
            url: URL to fetch
            method: HTTP method
            **kwargs: Additional arguments for requests

        Returns:
            Response object

        Raises:
            ValueError: If URL is disallowed by robots.txt
            requests.RequestException: If request fails
        """
        # Check robots.txt
        if not self.can_fetch(url):
            raise ValueError(f"URL disallowed by robots.txt: {url}")

        # Wait for rate limiting
        self.wait_if_needed(url)

        # Make request
        logger.debug(f"Making {method} request to {url}")
        response = requests.request(method, url, **kwargs)
        return response


# Global throttler instance
throttler = RequestThrottler(
    requests_per_second=1.0,
    user_agent="CrawlLama/1.0 (AI Research Tool)",
    respect_robots=True
)
