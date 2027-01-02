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
        elif user_query == "clear test notes":
            get_memory_store().clear_all()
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


def _ask(client: TestClient, api_key: str, query: str, *, write_memory: bool = False) -> str:
    headers = {"X-API-Key": api_key, "Origin": "http://localhost:3000"}
    if write_memory:
        headers["X-CSRF-Token"] = client.post("/csrf-token", headers=headers).json()["csrf_token"]
    response = client.post("/query", headers=headers, json={"query": query})
    assert response.status_code == 200, response.text
    return response.json()["answer"]


def test_clients_do_not_share_conversation(client):
    alice = _issue_key(client, f"alice-{uuid.uuid4().hex}")
    bob = _issue_key(client, f"bob-{uuid.uuid4().hex}")

    _ask(client, alice, "alice secret question")
    answer = _ask(client, bob, "bob question")

    assert "alice secret question" not in answer
    assert "alice secret question" in _ask(client, alice, "follow up")


def test_osint_quota_and_stats_follow_authenticated_owner(client, tmp_path, monkeypatch):
    from core.agent.osint_flow import OSINTFlow
    from core.osint.compliance import OSINTCompliance

    compliance = OSINTCompliance(str(tmp_path), {"osint": {"email_search_limit": 1}})
    compliance.accept_terms()
    flow = OSINTFlow(runtime.agent)

    def query(text, use_tools):
        if text == "usage":
            return "".join(flow._append_usage_stats(compliance))
        return flow._check_osint_compliance(compliance, text, "email_search") or "allowed"

    monkeypatch.setattr(runtime.agent, "query", query)
    owner = f"alice-{uuid.uuid4().hex}"
    alice = _issue_key(client, owner)
    second_key = _issue_key(client, owner)
    bob = _issue_key(client, f"bob-{uuid.uuid4().hex}")
    assert _ask(client, alice, "lookup") == "allowed"
    assert "Rate limit exceeded" in _ask(client, second_key, "lookup")
    assert "Email: 0/1" in _ask(client, alice, "usage")
    assert "Email: 1/1" in _ask(client, bob, "usage")
    assert _ask(client, bob, "lookup") == "allowed"
    assert compliance.get_usage_stats()["total_requests_last_hour"] == 0


def test_multihop_tools_see_callers_memory_and_hop_limit(client, monkeypatch):
    class MemoryReader:
        def query(self, query, max_hops):
            notes = get_memory_store().get_all_notes()
            return {"answer": ", ".join(note["text"] for note in notes), "steps": max_hops}

    monkeypatch.setattr(runtime, "multihop_agent", MemoryReader())
    alice_id = f"alice-{uuid.uuid4().hex}"
    alice = _issue_key(client, alice_id)
    bob = _issue_key(client, f"bob-{uuid.uuid4().hex}")
    get_rbac_manager().assign_role(alice_id, Role.USER)
    try:
        _ask(client, alice, "remember test note", write_memory=True)
    finally:
        get_rbac_manager().revoke_role(alice_id)
    for key, hops, expected in [(alice, 2, "Private test note"), (bob, 3, "")]:
        response = client.post(
            "/query", headers={"X-API-Key": key, "Origin": "http://localhost:3000"},
            json={"query": "Review my notes", "max_hops": hops, "use_multihop": True},
        )
        assert response.status_code == 200
        assert response.json()["answer"] == expected
        assert response.json()["steps"] == hops


def test_default_session_is_restored_after_request(client):
    default_session = runtime.agent.session
    _ask(client, API_KEY, "hello")
    assert runtime.agent.session is default_session
    assert default_session.conversation_history == []


def test_query_and_memory_endpoints_share_only_the_callers_notes(client):
    alice_id = f"alice-{uuid.uuid4().hex}"
    alice = _issue_key(client, alice_id)
    bob_id = f"bob-{uuid.uuid4().hex}"
    bob = _issue_key(client, bob_id)
    get_rbac_manager().assign_role(alice_id, Role.USER)
    get_rbac_manager().assign_role(bob_id, Role.USER)
    try:
        runtime.memory_store.add_note("Existing local note")
        _ask(client, alice, "remember test note", write_memory=True)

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
        get_rbac_manager().revoke_role(alice_id)
        get_rbac_manager().revoke_role(bob_id)


@pytest.mark.parametrize("endpoint", ["/query", "/osint/query"])
def test_query_memory_writes_require_write_role_and_csrf(client, endpoint):
    owner = f"user-{uuid.uuid4().hex}"
    key = _issue_key(client, owner)
    headers = {"X-API-Key": key, "Origin": "http://localhost:3000"}
    token = client.post("/csrf-token", headers=headers).json()["csrf_token"]
    authenticated_write = {**headers, "X-CSRF-Token": token}

    def ask(query_headers, query="remember test note"):
        response = client.post(endpoint, headers=query_headers, json={"query": query})
        assert response.status_code == 200
        return client.get("/memory/recall/notes", headers=headers).json()["results"]

    assert ask(authenticated_write) == []
    get_rbac_manager().assign_role(owner, Role.USER)
    try:
        assert ask(headers) == []
        assert ask({**headers, "X-CSRF-Token": "invalid"}) == []
        assert [note["text"] for note in ask(authenticated_write)] == ["Private test note"]
        assert [note["text"] for note in ask(headers, "clear test notes")] == ["Private test note"]
    finally:
        get_rbac_manager().revoke_role(owner)
    assert [note["text"] for note in ask(authenticated_write, "clear test notes")] == ["Private test note"]


def test_query_cache_keys_are_scoped_to_api_sessions(tmp_path, make_agent):
    sessions = PrincipalSessions(base_dir=tmp_path / "sessions")
    agent = make_agent(cache=object())
    agent.session = sessions.get("alice")
    assert agent._cache_policy("test question", True, False)[0]
    alice_key = agent._cache_policy("test question", True, False)[1]
    assert agent._cache_policy("test question", True, False)[1] == alice_key
    assert agent._cache_policy("test question", False, False)[1] != alice_key
    agent.session = sessions.get("bob")
    assert agent._cache_policy("test question", True, False)[1] != alice_key


def test_ambiguous_delete_preserves_memory(client):
    runtime.memory_store.add_note("Keep this note")
    headers = {"X-API-Key": API_KEY, "Origin": "http://localhost:3000"}
    headers["X-CSRF-Token"] = client.post("/csrf-token", headers=headers).json()["csrf_token"]
    for body in ({}, {"category": None}, {"value": "specific"}, {"category": "all", "value": "specific"},
                 {"category": "note", "value": ""}, {"category": "note", "vaule": "specific"}):
        assert client.request("DELETE", "/memory/forget", headers=headers, json=body).status_code == 422
    assert [note["text"] for note in runtime.memory_store.get_all_notes()] == ["Keep this note"]


def test_reused_osint_tool_uses_current_memory(tmp_path, monkeypatch):
    from core.memory.store import use_memory_store
    from tools.osint_tool import OSINTTool

    monkeypatch.chdir(tmp_path)
    alice = MemoryStore(str(tmp_path / "alice.json"))
    bob = MemoryStore(str(tmp_path / "bob.json"))
    with use_memory_store(lambda: alice):
        tool = OSINTTool(llm_client=None)
        monkeypatch.setattr(tool.compliance, "check_query", lambda *args: (True, ""))
        assert tool.process_query("remember note:alice note")["memory_operation"]["success"]
    with use_memory_store(lambda: bob):
        assert tool.process_query("recall notes")["memory_operation"]["data"]["notes"] == []
        assert tool.process_query("remember note:bob note")["memory_operation"]["success"]
    assert [note["text"] for note in alice.get_all_notes()] == ["alice note"]
    assert [note["text"] for note in bob.get_all_notes()] == ["bob note"]


@pytest.mark.asyncio
async def test_async_workers_preserve_request_memory(tmp_path):
    from core.memory.store import use_memory_store
    from utils.async_utils import AsyncBatchProcessor, AsyncSearchAggregator, run_async

    store = MemoryStore(str(tmp_path / "scoped.json"))

    def check_store(_):
        return get_memory_store() is store

    async def scoped():
        return check_store(None)

    with use_memory_store(lambda: store):
        assert run_async(scoped())
        result = await AsyncSearchAggregator().search_one(check_store, "query", "test")
        assert result["result"] is True
        assert await AsyncBatchProcessor().process_batch([1, 2], check_store) == [True, True]


def test_cache_and_context_mode_logs_omit_query(tmp_path, caplog):
    from core.cache import CacheManager

    query = "private query marker"
    cache = CacheManager(str(tmp_path / "cache"))
    with caplog.at_level("DEBUG", logger="crawllama"):
        assert SearchAgent._strip_context_mode_prefix("<" + query) == (query, True)
        assert cache.get(query) is None
        cache.set(query, "answer")
        assert cache.get(query) == "answer"
        assert CacheManager(str(cache.cache_dir)).get(query) == "answer"
    assert query not in caplog.text
