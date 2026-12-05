"""Rejections from inner middleware are still audited and get security headers."""
import pytest
from fastapi.testclient import TestClient

from app import API_KEY, _grant_bootstrap_admin_role, app


@pytest.fixture
def client():
    _grant_bootstrap_admin_role()
    return TestClient(app)


def test_csrf_rejection_carries_security_headers(client):
    response = client.post(
        "/cache/clear",
        headers={"X-API-Key": API_KEY, "Origin": "http://evil.example"},
    )
    assert response.status_code == 403
    assert response.headers["X-Content-Type-Options"] == "nosniff"


def test_csrf_rejection_is_audited(client, monkeypatch):
    import app as app_module

    logged = []
    monkeypatch.setattr(app_module.audit_logger, "log_api_request", lambda **kw: logged.append(kw))
    client.post("/cache/clear", headers={"X-API-Key": API_KEY, "Origin": "http://evil.example"})
    assert any(entry["endpoint"] == "/cache/clear" and entry["status_code"] == 403 for entry in logged)


@pytest.mark.parametrize(("path", "endpoint"), [
    ("/plugins/private-test-value/load", "/plugins/{plugin_name}/load"),
    ("/unknown/private-test-value", "<unmatched>"),
])
def test_request_logs_omit_client_path_values(client, monkeypatch, caplog, path, endpoint):
    from api import middleware

    logged = []
    monkeypatch.setattr(middleware.audit_logger, "log_api_request", lambda **kw: logged.append(kw))
    with caplog.at_level("INFO", logger="crawllama"):
        client.post(path, headers={"Origin": "https://untrusted.example"})
    assert logged[0]["endpoint"] == endpoint
    messages = [r.getMessage() for r in caplog.records if r.name == "crawllama"]
    assert any(endpoint in message for message in messages)
    assert all("private-test-value" not in message for message in messages)


def test_audit_hashes_ip_shaped_api_key(client, monkeypatch):
    from api import middleware

    logged = []
    monkeypatch.setattr(middleware.audit_logger, "log_api_request", lambda **kw: logged.append(kw))
    key = "192.0.2.42"
    client.get("/cache/stats", headers={"X-API-Key": key})
    assert len(logged) == 1
    assert key not in logged[0]["user_id"]
