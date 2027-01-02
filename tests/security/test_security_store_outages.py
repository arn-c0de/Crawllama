"""Verify Redis outages and misses never fall back to stale security state."""
from threading import get_ident
from unittest.mock import Mock

import pytest
from fastapi.testclient import TestClient
from httpx import ASGITransport, AsyncClient

from api import dependencies, runtime, startup
from api.routers import admin, system
from app import API_KEY, app
from core import api_key_manager, csrf_manager, rbac_manager
from core.rbac_manager import Role
from utils.redis_utils import SecurityStoreUnavailable


@pytest.fixture
def redis_store(monkeypatch, fake_redis_server, fake_redis):
    server, redis = fake_redis_server, fake_redis
    monkeypatch.setattr(csrf_manager, "connect_redis", lambda *args, **kwargs: redis)
    monkeypatch.setattr(rbac_manager, "connect_redis", lambda *args, **kwargs: redis)
    return server, redis


def test_redis_role_outage_cannot_reuse_local_role(redis_store):
    server, _ = redis_store
    roles = rbac_manager.RBACManager()
    principal = "legacy:account"
    roles.memory_roles[principal] = Role.ADMIN

    assert roles.get_role(principal) == Role.READ_ONLY
    assert roles.assign_role(principal, Role.USER)
    assert roles.list_roles() == {principal: "user"}

    server.connected = False
    with pytest.raises(SecurityStoreUnavailable):
        roles.check_permission(principal, Role.ADMIN)
    with pytest.raises(SecurityStoreUnavailable):
        roles.assign_role(principal, Role.ADMIN)
    with pytest.raises(SecurityStoreUnavailable):
        roles.revoke_role(principal)

    server.connected = True
    assert roles.get_role(principal) == Role.USER
    assert roles.revoke_role(principal)
    assert roles.get_role(principal) == Role.READ_ONLY


def test_redis_csrf_outage_cannot_issue_or_reuse_local_token(redis_store, monkeypatch):
    server, _ = redis_store
    tokens = csrf_manager.CSRFManager()
    principal = "legacy:account"
    active = tokens.generate_token(principal)
    tokens.memory_tokens[principal] = ("old-token", float("inf"))
    monkeypatch.setattr(system, "csrf_manager", tokens)
    monkeypatch.setattr(dependencies, "request_counts", {})
    monkeypatch.setattr(runtime, "redis_rate_limiter", None)
    server.connected = False

    for action in (tokens.generate_token, tokens.revoke_token, lambda owner: tokens.validate_token(owner, "old-token")):
        with pytest.raises(SecurityStoreUnavailable):
            action(principal)

    response = TestClient(app).post("/csrf-token", headers={"X-API-Key": API_KEY})
    assert response.status_code == 503

    server.connected = True
    assert tokens.validate_token(principal, active)
    assert not tokens.validate_token(principal, "old-token")


@pytest.mark.parametrize("kind", ["roles", "csrf", "keys"])
def test_strict_startup_requires_the_configured_redis_store(monkeypatch, tmp_path, kind):
    from utils import redis_utils

    monkeypatch.setenv("SECURITY_STRICT_MODE", "true")
    monkeypatch.setenv("REDIS_URL", "rediss://security.example/0")
    monkeypatch.setattr(redis_utils.ConnectionPool, "from_url", Mock())
    connection = Mock()
    connection.ping.side_effect = redis_utils.redis.ConnectionError("store offline")
    monkeypatch.setattr(redis_utils.redis, "Redis", Mock(return_value=connection))
    constructors = {
        "roles": rbac_manager.RBACManager,
        "csrf": csrf_manager.CSRFManager,
        "keys": lambda: api_key_manager.APIKeyManager(storage_file=tmp_path / "api_keys.json"),
    }

    with pytest.raises(SecurityStoreUnavailable, match="configured Redis is unavailable"):
        constructors[kind]()


@pytest.mark.parametrize("configured", [None, ""])
def test_strict_mode_without_redis_does_not_probe_the_default_server(monkeypatch, configured):
    from utils import redis_utils

    monkeypatch.setenv("SECURITY_STRICT_MODE", "true")
    if configured is None:
        monkeypatch.delenv("REDIS_URL", raising=False)
    else:
        monkeypatch.setenv("REDIS_URL", configured)
    pool = Mock()
    monkeypatch.setattr(redis_utils.ConnectionPool, "from_url", pool)
    rate_limiter = Mock()
    monkeypatch.setattr(startup, "RedisRateLimiter", rate_limiter)

    assert redis_utils.connect_redis("Roles") is None
    assert startup._create_redis_rate_limiter() is None
    with pytest.raises(SecurityStoreUnavailable, match="configure REDIS_URL"):
        redis_utils.connect_redis("Migrated key store", allow_fallback=False)
    pool.assert_not_called()
    rate_limiter.assert_not_called()


def test_strict_startup_refuses_to_continue_without_bootstrap_role(monkeypatch, caplog):
    monkeypatch.setenv("SECURITY_STRICT_MODE", "true")
    failure = SecurityStoreUnavailable("fixture backend detail")
    monkeypatch.setattr(startup.rbac_manager, "assign_role", Mock(side_effect=failure))

    with pytest.raises(RuntimeError, match="Could not establish the bootstrap admin role"):
        startup._grant_bootstrap_admin_role()
    assert "fixture backend detail" not in caplog.text


@pytest.mark.asyncio
@pytest.mark.parametrize(("method", "path", "router_module", "manager", "operation", "result"), [
    ("GET", "/admin/roles/me", admin, "rbac_manager", "get_role", Role.READ_ONLY),
    ("POST", "/csrf-token", system, "csrf_manager", "generate_token", "fixture-token"),
])
async def test_security_store_io_runs_off_the_api_event_loop(
    monkeypatch, method, path, router_module, manager, operation, result,
):
    loop_thread = get_ident()
    calls = []

    def store_call(_owner):
        calls.append(get_ident())
        return result

    monkeypatch.setattr(getattr(router_module, manager), operation, store_call)
    monkeypatch.setattr(dependencies, "request_counts", {})
    monkeypatch.setattr(runtime, "redis_rate_limiter", None)
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://testserver") as client:
        response = await client.request(method, path, headers={"X-API-Key": API_KEY})

    assert response.status_code == 200
    assert len(calls) == 1
    assert calls[0] != loop_thread
