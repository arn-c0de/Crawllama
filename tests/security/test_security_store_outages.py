"""Verify Redis outages and misses never fall back to stale security state."""
import fakeredis
import pytest
from fastapi.testclient import TestClient

from api import dependencies, runtime
from api.routers import system
from app import API_KEY, app
from core import csrf_manager, rbac_manager
from core.rbac_manager import Role
from utils.redis_utils import SecurityStoreUnavailable


@pytest.fixture
def redis_store(monkeypatch):
    server = fakeredis.FakeServer()
    redis = fakeredis.FakeStrictRedis(server=server, decode_responses=True)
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
