"""Rate limiting and robots.txt compliance for web requests."""
import time
from collections.abc import Callable
from threading import Lock
from urllib.parse import urlparse
from urllib.robotparser import RobotFileParser
from weakref import WeakValueDictionary

import requests

from utils.http_response import response_text
from utils.logger import Logger

logger = Logger.get(__name__)

# robots.txt files beyond this size are not downloaded
ROBOTS_MAX_SIZE_MB = 0.5
_MAX_ROBOTS_CACHE_ENTRIES = 64
_MAX_TRACKED_CRAWL_DOMAINS = 1024
_MAX_ROBOTS_CRAWL_DELAY = 30.0

# User-Agent the throttler sends for robots.txt and matches rules against
_ROBOTS_USER_AGENT = "CrawlLama/1.0"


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
        self.last_request_time: dict[str, tuple[float, float]] = {}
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
            now = time.monotonic()
            last_slot, _ = self.last_request_time.get(domain, (now - interval, now))
            if domain not in self.last_request_time and len(self.last_request_time) >= _MAX_TRACKED_CRAWL_DOMAINS:
                expired = [host for host, (_, retain_until) in self.last_request_time.items() if retain_until <= now]
                for host in expired:
                    del self.last_request_time[host]
                if len(self.last_request_time) >= _MAX_TRACKED_CRAWL_DOMAINS:
                    raise ValueError("Too many active crawler domains")
            slot = max(now, last_slot + interval)
            self.last_request_time[domain] = (slot, slot + max(interval, _MAX_ROBOTS_CRAWL_DELAY))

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
        return (urlparse(url).hostname or "").rstrip(".")


class RobotsChecker:
    """Check robots.txt compliance for web scraping."""

    def __init__(
        self,
        user_agent: str = _ROBOTS_USER_AGENT,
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
        # one lock per robots.txt URL, held only while that file is downloaded
        self._fetch_locks: WeakValueDictionary[str, Lock] = WeakValueDictionary()

    def _get_robots_url(self, url: str) -> str:
        """
        Get robots.txt URL for a given URL.

        Args:
            url: Full URL

        Returns:
            robots.txt URL
        """
        parsed = urlparse(url)
        authority = parsed.netloc.rsplit("@", 1)[-1]
        return f"{parsed.scheme}://{authority}/robots.txt"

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
            if response is None:
                raise ValueError("No usable robots.txt response")
            # Only a definitive missing file permits a crawl without rules.
            if response.status_code in (404, 410):
                parser.allow_all = True  # type: ignore[attr-defined]  # set by the stdlib, missing in typeshed
            elif response.status_code == 200:
                parser.parse(response_text(response).splitlines())
            else:
                parser.disallow_all = True  # type: ignore[attr-defined]  # as above
            logger.info("Fetched robots.txt (HTTP %d)", response.status_code)

        except Exception as e:
            logger.warning("Failed to fetch robots.txt (%s)", type(e).__name__)
            # RobotFileParser exposes disallow_all as a boolean attribute, not a callable.
            parser.disallow_all = True  # type: ignore[attr-defined]  # as above
            parser.allow_all = False  # type: ignore[attr-defined]  # as above

        with self.lock:
            self.parsers.pop(robots_url, None)
            self.parsers[robots_url] = parser
            self.last_fetch[robots_url] = time.monotonic()
            if len(self.parsers) > _MAX_ROBOTS_CACHE_ENTRIES:
                oldest = next(iter(self.parsers))
                del self.parsers[oldest]
                del self.last_fetch[oldest]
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

        parser = self._current_parser(robots_url)
        can_fetch = parser.can_fetch(self.user_agent, url)
        logger.debug("robots.txt check: %s", can_fetch)
        return can_fetch

    def _cached_parser(self, robots_url: str) -> RobotFileParser | None:
        with self.lock:
            parser = self.parsers.get(robots_url)
            if parser is not None and time.monotonic() - self.last_fetch[robots_url] < self.cache_ttl:
                return parser
        return None

    def _current_parser(self, robots_url: str) -> RobotFileParser:
        """Cached parser while it is fresh, else a newly fetched one.

        The download (DNS, retries, up to 10 s timeout each) runs outside the
        shared lock: one slow robots.txt must not block the checks for every
        other domain. A lock per robots URL still prevents duplicate fetches.
        """
        parser = self._cached_parser(robots_url)
        if parser is not None:
            return parser
        with self.lock:
            fetch_lock = self._fetch_locks.get(robots_url)
            if fetch_lock is None:
                fetch_lock = self._fetch_locks[robots_url] = Lock()
        with fetch_lock:
            # another thread may have fetched it while this one waited
            return self._cached_parser(robots_url) or self._fetch_robots(robots_url)

    def get_crawl_delay(self, url: str) -> float | None:
        """
        Get crawl delay from robots.txt.

        Args:
            url: URL to check

        Returns:
            Crawl delay in seconds or None
        """
        robots_url = self._get_robots_url(url)

        delay = self._current_parser(robots_url).crawl_delay(self.user_agent)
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
    MAX_CRAWL_DELAY = _MAX_ROBOTS_CRAWL_DELAY

    def __init__(
        self,
        requests_per_second: float = 1.0,
        user_agent: str = _ROBOTS_USER_AGENT,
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
