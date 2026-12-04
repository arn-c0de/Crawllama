"""API clients get their own conversation session (1.4.12)."""
import uuid

import pytest
from fastapi.testclient import TestClient

from api import runtime
from api.sessions import PrincipalSessions
from app import API_KEY, _grant_bootstrap_admin_role, app
from core.agent.agent import SearchAgent
from core.agent.session import SessionManager
from core.api_key_manager import get_api_key_manager
from core.memory_store import MemoryStore, get_memory_store
from core.rbac_manager import Role, get_rbac_manager


class RecordingAgent:
    """Minimal agent: remembers each query in whatever session is active."""

    def __init__(self, tmp_path):
        self.session = SessionManager(session_file=tmp_path / "default.json")

    def query(self, user_query, use_tools=True):
        if user_query == "remember test note":
            get_memory_store().add_note("Private test note")
        self.session.record_history(user_query, f"answer to {user_query}", context_limit=1000)
        return f"seen: {[e['query'] for e in self.session.conversation_history]}"


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setattr(get_api_key_manager(), "storage_file", tmp_path / "api_keys.json")
    monkeypatch.setattr(runtime, "agent", RecordingAgent(tmp_path))
    monkeypatch.setattr(runtime, "sessions", PrincipalSessions(base_dir=tmp_path / "sessions"))
    monkeypatch.setattr(runtime, "memory_store", MemoryStore(str(tmp_path / "memory.json")))
    _grant_bootstrap_admin_role()
    return TestClient(app)


def _issue_key(client: TestClient, owner: str) -> str:
    headers = {"X-API-Key": API_KEY, "Origin": "http://localhost:3000"}
    token = client.post("/csrf-token", headers=headers).json()["csrf_token"]
    response = client.post(
        "/admin/api-keys/generate", headers={**headers, "X-CSRF-Token": token}, json={"user_id": owner}
    )
    return response.json()["api_key"]


def _ask(client: TestClient, api_key: str, query: str) -> str:
    response = client.post(
        "/query", headers={"X-API-Key": api_key, "Origin": "http://localhost:3000"}, json={"query": query}
    )
    assert response.status_code == 200, response.text
    return response.json()["answer"]


def test_clients_do_not_share_conversation(client):
    alice = _issue_key(client, f"alice-{uuid.uuid4().hex}")
    bob = _issue_key(client, f"bob-{uuid.uuid4().hex}")

    _ask(client, alice, "alice secret question")
    answer = _ask(client, bob, "bob question")

    assert "alice secret question" not in answer
    assert "alice secret question" in _ask(client, alice, "follow up")


def test_default_session_is_restored_after_request(client):
    default_session = runtime.agent.session
    _ask(client, API_KEY, "hello")
    assert runtime.agent.session is default_session
    assert default_session.conversation_history == []


def test_query_and_memory_endpoints_share_only_the_callers_notes(client):
    alice = _issue_key(client, f"alice-{uuid.uuid4().hex}")
    bob_id = f"bob-{uuid.uuid4().hex}"
    bob = _issue_key(client, bob_id)
    get_rbac_manager().assign_role(bob_id, Role.USER)
    try:
        runtime.memory_store.add_note("Existing local note")
        _ask(client, alice, "remember test note")

        bob_headers = {"X-API-Key": bob, "Origin": "http://localhost:3000"}
        bob_notes = client.get("/memory/recall/notes", headers=bob_headers)
        assert bob_notes.status_code == 200
        assert bob_notes.json()["results"] == []

        token = client.post("/csrf-token", headers=bob_headers).json()["csrf_token"]
        bob_headers["X-CSRF-Token"] = token
        cleared = client.request("DELETE", "/memory/forget", headers=bob_headers, json={"category": "all"})
        assert cleared.status_code == 200
        assert client.post("/cache/clear", headers=bob_headers).status_code == 403

        alice_notes = client.get("/memory/recall/notes", headers={"X-API-Key": alice})
        local_notes = client.get("/memory/recall/notes", headers={"X-API-Key": API_KEY})
        assert [note["text"] for note in alice_notes.json()["results"]] == ["Private test note"]
        assert [note["text"] for note in local_notes.json()["results"]] == ["Existing local note"]
    finally:
        get_rbac_manager().revoke_role(bob_id)


def test_query_cache_keys_are_scoped_to_api_sessions(tmp_path, monkeypatch):
    sessions = PrincipalSessions(base_dir=tmp_path / "sessions")
    agent = SearchAgent.__new__(SearchAgent)
    agent.cache = object()
    agent.enable_web = True
    for method in ("_is_result_reference", "_is_explicit_web_search_intent", "_depends_on_conversation"):
        monkeypatch.setattr(agent, method, lambda query: False)

    agent.session = sessions.get("alice")
    assert agent._cache_policy("test question", True, False)[0]
    alice_key = agent._cache_policy("test question", True, False)[1]
    assert agent._cache_policy("test question", True, False)[1] == alice_key
    assert agent._cache_policy("test question", False, False)[1] != alice_key
    agent.session = sessions.get("bob")
    assert agent._cache_policy("test question", True, False)[1] != alice_key
