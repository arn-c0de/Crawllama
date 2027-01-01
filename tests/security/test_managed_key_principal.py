"""Managed API keys act for the principal they were issued to (1.4.12)."""
import uuid

import pytest
from fastapi.testclient import TestClient

from api.models import RoleAssignmentRequest
from app import API_KEY, _grant_bootstrap_admin_role, app
from core.api_key_manager import get_api_key_manager

ORIGIN = {"Origin": "http://localhost:3000"}


@pytest.fixture
def client(tmp_path, monkeypatch):
    # Keep issued keys out of the real key store
    monkeypatch.setattr(get_api_key_manager(), "storage_file", tmp_path / "api_keys.json")
    _grant_bootstrap_admin_role()
    return TestClient(app)


def _csrf_headers(client: TestClient, api_key: str) -> dict:
    headers = {"X-API-Key": api_key, **ORIGIN}
    token = client.post("/csrf-token", headers=headers).json()["csrf_token"]
    return {**headers, "X-CSRF-Token": token}


def test_managed_key_lists_and_revokes_its_owners_keys(client):
    owner = f"user-{uuid.uuid4().hex}"
    admin = _csrf_headers(client, API_KEY)
    issued = client.post("/admin/api-keys/generate", headers=admin, json={"user_id": owner})
    assert issued.status_code == 200
    assert issued.headers["Cache-Control"] == "no-store"
    managed_key, key_id = issued.json()["api_key"], issued.json()["key_id"]

    managed = _csrf_headers(client, managed_key)

    response = client.get("/admin/api-keys/list", headers=managed)
    assert response.headers["Cache-Control"] == "no-store"
    listed = response.json()
    assert listed["total_keys"] == 1
    assert listed["keys"][0]["key_id"] == key_id

    revoked = client.delete(f"/admin/api-keys/revoke/{key_id}", headers=managed)
    assert revoked.status_code == 200


def test_role_assigned_via_key_applies_to_owner(client):
    owner = f"user-{uuid.uuid4().hex}"
    admin = _csrf_headers(client, API_KEY)
    managed_key = client.post(
        "/admin/api-keys/generate", headers=admin, json={"user_id": owner}
    ).json()["api_key"]

    assert client.get("/admin/roles/me", headers={"X-API-Key": managed_key}).json()["role"] == "read_only"

    assigned = client.post(
        "/admin/roles/assign", headers=admin,
        json={"api_key_to_manage": managed_key, "role": "user"},
    )
    assert assigned.status_code == 200
    assert client.get("/admin/roles/me", headers={"X-API-Key": managed_key}).json()["role"] == "user"

    revoked = client.request("DELETE", "/admin/roles/revoke", headers=admin, json={"api_key_to_revoke": managed_key})
    assert revoked.status_code == 200
    assert client.get("/admin/roles/me", headers={"X-API-Key": managed_key}).json()["role"] == "read_only"


def test_admin_can_remove_account_role_using_a_retired_key(client):
    manager = get_api_key_manager()
    owner = uuid.uuid4().hex
    retired, retired_id = manager.generate_key(owner)
    remaining, _ = manager.generate_key(owner)
    admin = _csrf_headers(client, API_KEY)

    assigned = client.post(
        "/admin/roles/assign", headers=admin, json={"api_key_to_manage": retired, "role": "admin"}
    )
    assert assigned.status_code == 200
    assert client.delete(f"/admin/api-keys/revoke/{retired_id}", headers=admin).status_code == 200
    assert client.get("/admin/roles/me", headers={"X-API-Key": retired}).status_code == 401
    assert client.get("/admin/roles/me", headers={"X-API-Key": remaining}).json()["role"] == "admin"

    revoked = client.request("DELETE", "/admin/roles/revoke", headers=admin, json={"api_key_to_revoke": retired})
    assert revoked.json()["status"] == "success"
    assert client.get("/admin/roles/me", headers={"X-API-Key": remaining}).json()["role"] == "read_only"


def test_role_assignment_masks_key():
    key = "test-role-assignment-key"
    assignment = RoleAssignmentRequest(api_key_to_manage=key, role="user")
    assert key not in repr(assignment)
    assert key not in assignment.model_dump_json()


def test_missing_role_does_not_echo_submitted_key(client):
    key = "test-key-for-role-assignment"
    response = client.post(
        "/admin/roles/assign", headers=_csrf_headers(client, API_KEY),
        json={"api_key_to_manage": key},
    )
    assert response.status_code == 422
    assert key not in response.text
    assert response.json()["detail"][0]["loc"] == ["body", "role"]


def test_rotation_preserves_original_expiry(client):
    manager = get_api_key_manager()
    owner = uuid.uuid4().hex
    original, _ = manager.generate_key(owner, expiry_days=1)
    response = client.post("/admin/api-keys/rotate", headers=_csrf_headers(client, original))
    assert response.status_code == 200
    manager.rotate_key(response.json()["new_api_key"], expiry_days=0)
    keys = manager.list_keys(owner)
    assert len(keys) == 3
    assert keys[0]["expires_at"] is not None
    assert len({key["expires_at"] for key in keys}) == 1
