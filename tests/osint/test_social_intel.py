"""Tests for SocialIntelligence networking behavior (robots.txt caching)."""
import asyncio

import requests

from core.osint.social_intel import SocialIntelligence

ROBOTS_BODY = "User-agent: *\nDisallow: /private/\n"


class _FakeFetcher:
    """Counts robots.txt fetches and returns a canned response."""

    def __init__(self, status: int = 200, body: str = ROBOTS_BODY, error: Exception | None = None):
        self.status = status
        self.body = body
        self.error = error
        self.calls = 0

    def __call__(self, url: str):
        self.calls += 1
        if self.error is not None:
            raise self.error
        response = requests.Response()
        response.status_code = self.status
        response._content = self.body.encode()
        return response


class TestRobotsCache:
    async def test_robots_txt_fetched_once_per_host(self):
        intel = SocialIntelligence()
        intel._robots.fetch = _FakeFetcher()

        assert await intel._check_robots_permission("https://example.com/alice") is True
        assert await intel._check_robots_permission("https://example.com/bob") is True
        assert intel._robots.fetch.calls == 1

    async def test_robots_txt_disallow_is_enforced_from_cache(self):
        intel = SocialIntelligence()
        intel._robots.fetch = _FakeFetcher()

        assert await intel._check_robots_permission("https://example.com/private/x") is False
        assert await intel._check_robots_permission("https://example.com/private/y") is False
        assert intel._robots.fetch.calls == 1

    async def test_fetch_failure_is_cached_and_forbids(self):
        intel = SocialIntelligence()
        intel._robots.fetch = _FakeFetcher(error=ConnectionError("unreachable"))

        assert await intel._check_robots_permission("https://down.example/alice") is False
        assert await intel._check_robots_permission("https://down.example/bob") is False
        assert intel._robots.fetch.calls == 1

    async def test_missing_robots_txt_allows_and_server_error_forbids(self):
        for status, allowed in ((404, True), (403, False), (503, False)):
            intel = SocialIntelligence()
            intel._robots.fetch = _FakeFetcher(status=status, body="")
            assert await intel._check_robots_permission("https://example.com/alice") is allowed

    async def test_cache_expires_after_ttl(self):
        intel = SocialIntelligence()
        intel._robots.cache_ttl = 0.01
        intel._robots.fetch = _FakeFetcher()

        await intel._check_robots_permission("https://example.com/alice")
        await asyncio.sleep(0.02)
        await intel._check_robots_permission("https://example.com/bob")
        assert intel._robots.fetch.calls == 2

    async def test_separate_hosts_fetch_separately(self):
        intel = SocialIntelligence()
        intel._robots.fetch = _FakeFetcher()

        await intel._check_robots_permission("https://a.example/alice")
        await intel._check_robots_permission("https://b.example/alice")
        assert intel._robots.fetch.calls == 2
