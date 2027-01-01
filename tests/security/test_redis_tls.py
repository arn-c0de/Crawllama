from unittest.mock import Mock

import pytest

from utils.redis_rate_limiter import RedisRateLimiter
from utils.redis_utils import ConnectionPool, connect_redis, require_secure_redis_transport


@pytest.mark.parametrize("create", [RedisRateLimiter, lambda **kwargs: connect_redis("test", **kwargs)])
@pytest.mark.parametrize("query_option", ["ssl_cert_reqs=none", "ssl_cert_reqs=optional", "ssl_check_hostname=false"])
def test_redis_tls_policy_applies_before_pool_creation(monkeypatch, create, query_option):
    pool = Mock()
    monkeypatch.setattr(ConnectionPool, "from_url", pool)
    with pytest.raises(ValueError, match="verification"):
        create(redis_url=f"rediss://redis.example/0?{query_option}")
    pool.assert_not_called()


@pytest.mark.parametrize("create", [RedisRateLimiter, lambda **kwargs: connect_redis("test", **kwargs)])
def test_redis_tls_clients_explicitly_verify_certificates_and_hostnames(monkeypatch, create):
    pool = Mock()
    monkeypatch.setattr(ConnectionPool, "from_url", pool)
    monkeypatch.setattr("redis.Redis", Mock())
    create(redis_url="rediss://redis.example/0?ssl_ca_certs=/etc/redis/ca.pem")
    assert pool.call_args.kwargs["ssl_cert_reqs"] == "required"
    assert pool.call_args.kwargs["ssl_check_hostname"] is True


@pytest.mark.parametrize("url", [
    "redis://localhost/0",
    "redis://[::1]/0",
    "unix:///run/redis/redis.sock",
    "rediss://redis.example/0",
])
def test_strict_redis_accepts_local_transports_and_verified_tls(url):
    require_secure_redis_transport(url)


@pytest.mark.parametrize("url", [
    "redis://redis.example/0",
    "redis://192.0.2.1/0",
    "rediss://redis.example/0?ssl_check_hostname=false",
])
def test_strict_redis_requires_verification_for_remote_transports(url):
    with pytest.raises(ValueError, match="Strict mode"):
        require_secure_redis_transport(url)
