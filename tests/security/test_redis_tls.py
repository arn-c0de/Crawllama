from unittest.mock import Mock

import pytest

from utils.redis_rate_limiter import RedisRateLimiter
from utils.redis_utils import ConnectionPool, connect_redis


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
