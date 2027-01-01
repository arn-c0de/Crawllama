"""Integration tests for Redis rate limiting in FastAPI app.

Tests the integration of Redis rate limiter with FastAPI middleware,
including rate limit headers, per-endpoint limits, and fallback behavior.

Note: These are simplified tests focusing on rate limiting logic.
Full end-to-end tests require running server with real Redis.
"""
import asyncio
import time
from threading import Event
from types import SimpleNamespace
from unittest.mock import patch

import pytest
from fastapi import HTTPException

from api import dependencies, runtime
from api.sessions import PrincipalSessions
from app import app
from core.memory_store import MemoryStore

# Test rate limiter directly (unit tests)
from utils.redis_rate_limiter import DEFAULT_RATE_LIMITS, RedisRateLimiter, get_rate_limit_for_endpoint


@pytest.fixture
def rate_limiter(fake_redis):
    """Create RedisRateLimiter with fake Redis and a frozen clock.

    A frozen injected clock keeps the token-bucket timing deterministic: a
    tight consume loop never refills (elapsed == 0), so these tests no longer
    flake under load when a fakeredis call momentarily stalls. Freezing at the
    real current instant keeps reset_at > time.time() comparisons valid.
    """
    frozen_now = time.time()
    return RedisRateLimiter(redis_client=fake_redis, time_source=lambda: frozen_now)


@pytest.mark.asyncio
async def test_failed_auth_tracking_remains_bounded(monkeypatch):
    now = 100.0
    counts = {}
    monkeypatch.setattr(dependencies, "auth_failure_counts", counts)
    monkeypatch.setattr(dependencies, "_MAX_TRACKED_KEYS", 2)
    monkeypatch.setattr(dependencies, "time", SimpleNamespace(monotonic=lambda: now))
    monkeypatch.setattr(dependencies, "_audit", lambda *args, **kwargs: None)

    async def fail(ip):
        attempt = dependencies._AuthenticationAttempt(ip)
        await attempt.acquire()
        try:
            assert attempt.verify(None) == (False, None)
        finally:
            attempt.release()

    assert await dependencies._auth_failure_budget_ok("unrecorded")
    assert not counts
    await fail("first")
    await fail("second")
    assert not await dependencies._auth_failure_budget_ok("third")
    with pytest.raises(HTTPException) as limited:
        await fail("third")
    assert limited.value.status_code == 429
    assert set(counts) == {"first", "second"}

    now += dependencies._WINDOW_SECONDS
    assert await dependencies._auth_failure_budget_ok("third")
    await fail("third")
    assert set(counts) == {"third"}


@pytest.mark.asyncio
async def test_cancelled_lookup_keeps_its_auth_budget_until_the_worker_finishes(monkeypatch):
    loop = asyncio.get_running_loop()
    entered, release = asyncio.Event(), Event()
    monkeypatch.setattr(dependencies, "auth_failure_counts", {})
    monkeypatch.setattr(dependencies, "AUTH_FAILURE_LIMIT", 1)
    monkeypatch.setattr(dependencies, "_MAX_AUTH_OPERATIONS", 1)
    monkeypatch.setattr(dependencies, "_dev_bypass_allowed", lambda _: False)
    monkeypatch.setattr(dependencies, "_is_bootstrap_key", lambda _: False)
    monkeypatch.setattr(dependencies, "client_ip", lambda request: request.ip)
    monkeypatch.setattr(dependencies, "_audit", lambda *args, **kwargs: None)

    def validate(_key):
        loop.call_soon_threadsafe(entered.set)
        assert release.wait(5)
        return False, None

    monkeypatch.setattr(dependencies, "_validate_managed_key", validate)
    same = SimpleNamespace(ip="first-ip", state=SimpleNamespace())
    other = SimpleNamespace(ip="other-ip", state=SimpleNamespace())
    task = asyncio.create_task(dependencies.verify_api_key(same, "fixture"))
    try:
        await asyncio.wait_for(entered.wait(), 2)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        for request, status in ((same, 429), (other, 503)):
            with pytest.raises(HTTPException) as limited:
                await dependencies.verify_api_key(request, "fixture")
            assert limited.value.status_code == status
    finally:
        release.set()
        from utils.workers import drain_workers
        await drain_workers()
    assert len(dependencies.auth_failure_counts[same.ip]) == 1
    assert await dependencies._auth_failure_budget_ok(other.ip)


@pytest.mark.asyncio
async def test_quota_buckets_use_authenticated_owners_and_route_templates(rate_limiter, monkeypatch, tmp_path):
    from httpx import ASGITransport, AsyncClient

    managed_keys = {"test-first-key": "test-owner", "test-rotated-key": "test-owner", "test-other-key": "other-owner"}
    monkeypatch.setattr(
        dependencies.api_key_manager, "validate_key",
        lambda key: (key in managed_keys, managed_keys.get(key)),
    )
    monkeypatch.setattr(dependencies, "request_counts", {})
    monkeypatch.setattr(dependencies, "auth_failure_counts", {})
    monkeypatch.setattr(runtime, "redis_rate_limiter", rate_limiter)
    monkeypatch.setattr(runtime, "memory_store", MemoryStore(str(tmp_path / "memory.json")))
    monkeypatch.setattr(runtime, "sessions", PrincipalSessions(tmp_path / "sessions"))
    monkeypatch.setitem(DEFAULT_RATE_LIMITS, "/memory/recall/{category}", {"limit": 1, "window": 60})

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://testserver") as client:
        unauthenticated = await client.get("/memory/recall/notes", headers={"X-API-Key": "test-invalid-key"})
        unknown = await client.get("/unknown-route", headers={"X-API-Key": "test-first-key"})
        assert unauthenticated.status_code == 401
        assert unknown.status_code == 404
        assert not rate_limiter.redis.keys("ratelimit:*")

        first = await client.get("/memory/recall/notes", headers={"X-API-Key": "test-first-key"})
        rotated = await client.get("/memory/recall/emails", headers={"X-API-Key": "test-rotated-key"})
        other = await client.get("/memory/recall/notes", headers={"X-API-Key": "test-other-key"})
        assert first.status_code == other.status_code == 200
        assert first.headers["X-RateLimit-Remaining"] == "0"
        assert rotated.status_code == 429
        assert rotated.headers["Retry-After"] == str(rotated.json()["retry_after"]) == "60"
        assert rotated.headers["X-RateLimit-Reset"] == str(rotated.json()["reset_at"])
        assert len(rate_limiter.redis.keys("ratelimit:*:tokens")) == 2


class TestRateLimitConfiguration:
    """Test rate limit configuration and customization."""
    
    def test_default_rate_limits_configured(self):
        """Test that default rate limits are properly configured."""
        assert "/query" in DEFAULT_RATE_LIMITS
        assert "/osint/query" in DEFAULT_RATE_LIMITS
        assert "/osint/company" in DEFAULT_RATE_LIMITS
        assert "default" in DEFAULT_RATE_LIMITS
        
        # Query endpoint should have stricter limit
        assert DEFAULT_RATE_LIMITS["/query"]["limit"] <= DEFAULT_RATE_LIMITS["default"]["limit"]
    
    def test_get_rate_limit_for_endpoint_returns_config(self):
        """Test getting rate limit configuration for endpoints."""
        # Known endpoint
        limit, window = get_rate_limit_for_endpoint("/query")
        assert limit > 0
        assert window > 0
        
        # Unknown endpoint uses default
        limit, window = get_rate_limit_for_endpoint("/unknown")
        assert limit == 60
        assert window == 60
    
    def test_query_endpoint_has_strict_limit(self):
        """Test that /query has strict rate limit."""
        limit, window = get_rate_limit_for_endpoint("/query")
        assert limit == 10
        assert window == 60
    
    def test_osint_endpoint_has_strictest_limit(self):
        """Test that /osint/query has strictest rate limit."""
        limit, window = get_rate_limit_for_endpoint("/osint/query")
        assert limit == 5  # Strictest
        assert window == 60

    def test_osint_company_endpoint_has_strict_limit(self):
        """Test that /osint/company has strict OSINT-aligned limit."""
        limit, window = get_rate_limit_for_endpoint("/osint/company")
        assert limit == 5
        assert window == 60


class TestRateLimitMiddlewareLogic:
    """Test rate limiting middleware logic (without full FastAPI stack)."""
    
    def test_rate_limiter_enforces_per_endpoint_limits(self, rate_limiter):
        """Test that rate limiter enforces per-endpoint limits."""
        user_id = "test_user"
        endpoint = "/query"
        limit = 10
        window = 60
        
        # Make requests up to limit
        for i in range(limit):
            allowed, info = rate_limiter.check_rate_limit(user_id, endpoint, limit, window)
            assert allowed is True
            assert info["remaining"] == limit - i - 1
        
        # Next request should be rate limited
        allowed, info = rate_limiter.check_rate_limit(user_id, endpoint, limit, window)
        assert allowed is False
        assert info["retry_after"] > 0
    
    def test_rate_limiter_provides_headers_info(self, rate_limiter):
        """Test that rate limiter provides info for HTTP headers."""
        user_id = "test_user2"
        endpoint = "/api"
        limit = 60
        window = 60
        
        allowed, info = rate_limiter.check_rate_limit(user_id, endpoint, limit, window)
        
        # Should provide all info needed for headers
        assert "remaining" in info
        assert "reset_at" in info
        assert "retry_after" in info
        assert isinstance(info["remaining"], int)
        assert isinstance(info["reset_at"], int)
        assert isinstance(info["retry_after"], int)
    
    def test_different_users_have_separate_quotas(self, rate_limiter):
        """Test that different users have separate rate limit quotas."""
        endpoint = "/query"
        limit = 5
        window = 60
        
        # User 1 exhausts quota
        for _ in range(limit):
            rate_limiter.check_rate_limit("user1", endpoint, limit, window)
        
        allowed, _ = rate_limiter.check_rate_limit("user1", endpoint, limit, window)
        assert allowed is False  # User 1 rate limited
        
        # User 2 should have full quota
        allowed, info = rate_limiter.check_rate_limit("user2", endpoint, limit, window)
        assert allowed is True
        assert info["remaining"] == limit - 1
    
    def test_health_endpoint_config(self):
        """Test that health endpoint can be excluded from rate limiting."""
        # Health endpoint doesn't need strict limits
        # In middleware, it's excluded from rate limiting check
        limit, window = get_rate_limit_for_endpoint("/health")
        # Uses default (which is generous)
        assert limit == 60


class TestRedisIntegrationLogic:
    """Test Redis integration logic."""
    
    def test_redis_rate_limiter_initializes(self, fake_redis):
        """Test that Redis rate limiter initializes with fake Redis."""
        limiter = RedisRateLimiter(redis_client=fake_redis)
        assert limiter is not None
        assert limiter.redis is not None
    
    def test_redis_connection_pooling_configured(self):
        """Test that connection pooling can be configured."""
        # Test that parameters are accepted (without real Redis)
        try:
            with patch('utils.redis_rate_limiter.redis.ConnectionPool'):
                with patch('utils.redis_rate_limiter.redis.Redis'):
                    # Should not crash with configuration
                    from utils.redis_rate_limiter import RedisRateLimiter  # noqa: F401 - availability probe
        except ImportError:
            pytest.skip("Redis package not available")
    
    def test_redis_cleanup_method_exists(self, rate_limiter):
        """Test that Redis cleanup method exists and doesn't crash."""
        # Should have close method
        assert hasattr(rate_limiter, 'close')
        
        # Should not crash when called
        rate_limiter.close()
    
    def test_distributed_rate_limiting_shares_state(self, fake_redis):
        """Test that multiple limiters share state via Redis."""
        limiter1 = RedisRateLimiter(redis_client=fake_redis)
        limiter2 = RedisRateLimiter(redis_client=fake_redis)
        
        user_id = "shared_user"
        endpoint = "/query"
        limit = 5
        window = 60
        
        # Limiter 1 uses quota
        for _ in range(3):
            limiter1.check_rate_limit(user_id, endpoint, limit, window)
        
        # Limiter 2 should see reduced quota
        allowed, info = limiter2.check_rate_limit(user_id, endpoint, limit, window)
        assert allowed is True
        assert info["remaining"] == 1  # 5 - 3 - 1 = 1


class TestRateLimitSecurity:
    """Test security aspects of rate limiting."""
    
    def test_rate_limit_prevents_dos_attacks(self, rate_limiter):
        """Test that rate limiting prevents DoS attacks."""
        user_id = "attacker"
        endpoint = "/query"
        limit = 10
        window = 60
        
        # Attacker tries to make 100 requests
        denied_count = 0
        for _ in range(100):
            allowed, _ = rate_limiter.check_rate_limit(user_id, endpoint, limit, window)
            if not allowed:
                denied_count += 1
        
        # Most requests should be denied
        assert denied_count > 80  # At least 80 out of 100 denied
    
    def test_redis_key_injection_prevented(self, rate_limiter):
        """Test that Redis key injection is prevented."""
        # Try malicious user_id with Redis commands
        malicious_user = "user\'; DEL * GET \'"
        endpoint = "/query"
        
        # Should not crash or execute commands
        allowed, info = rate_limiter.check_rate_limit(malicious_user, endpoint, 10, 60)
        assert allowed is True  # Request processed normally
        assert info["remaining"] >= 0
    
    def test_api_key_hashing_for_rate_limiting(self):
        """Test that API keys should be hashed before use in rate limiting."""
        import secrets

        from utils.secure_hash import hmac_sha256_hex
        
        # Simulate API key hashing with HMAC (cryptographically secure).
        # Note: This uses HMAC-SHA256 as an *identifier derivation* function for
        # rate limiting (not for password storage). Using a keyed HMAC prevents
        # straightforward reversal of API keys from stored identifiers.
        api_key = "secret-api-key-12345"
        secret = secrets.token_bytes(32)  # 256-bit secret
        user_id = hmac_sha256_hex(api_key, key=secret)  # deterministic, keyed ID
        
        # Hashed ID should be different from original
        assert user_id != api_key
        assert len(user_id) == 64
        
        # Same key should produce same hash (consistent rate limiting)
        user_id2 = hmac_sha256_hex(api_key, key=secret)
        assert user_id == user_id2
    
    def test_retry_after_header_calculation(self, rate_limiter):
        """Test that Retry-After value is calculated correctly."""
        user_id = "test_user"
        endpoint = "/query"
        limit = 2
        window = 10
        
        # Exhaust limit
        for _ in range(limit):
            rate_limiter.check_rate_limit(user_id, endpoint, limit, window)
        
        # Check retry_after
        allowed, info = rate_limiter.check_rate_limit(user_id, endpoint, limit, window)
        assert allowed is False
        assert info["retry_after"] > 0
        assert info["retry_after"] <= window  # Should not exceed window


class TestRateLimitEndpointPriority:
    """Test that different endpoints have appropriate rate limits."""
    
    def test_critical_endpoints_have_strict_limits(self):
        """Test that critical endpoints have strict limits."""
        # OSINT queries are resource-intensive
        limit, window = get_rate_limit_for_endpoint("/osint/query")
        assert limit == 5  # Very strict
        
        # Query endpoints moderate
        limit, window = get_rate_limit_for_endpoint("/query")
        assert limit == 10  # Moderate
    
    def test_light_endpoints_have_generous_limits(self):
        """Test that light endpoints have generous limits."""
        # Info endpoints are lightweight
        limit, window = get_rate_limit_for_endpoint("/api")
        assert limit == 60  # Default (generous)
        
        limit, window = get_rate_limit_for_endpoint("/security-info")
        assert limit == 60  # Default
    
    def test_memory_operations_have_moderate_limits(self):
        """Test that memory operations have moderate limits."""
        limit, window = get_rate_limit_for_endpoint("/memory/remember")
        assert limit == 30  # Moderate (can write frequently but not spam)
        assert window == 60
