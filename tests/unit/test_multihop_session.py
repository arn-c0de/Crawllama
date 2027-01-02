"""Only a completed multi-hop answer belongs in the caller's history."""
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from api import runtime
from api.models import QueryRequest
from api.routers.query import query_endpoint
from api.sessions import PrincipalSessions
from core.adaptive_hops import AdaptiveHopManager
from core.adaptive_integration import AdaptiveQueryProcessor
from core.agent.response_cache import needs_live_answer
from core.agent.session import SessionManager


@pytest.fixture
def sessions(tmp_path, monkeypatch):
    store = PrincipalSessions(tmp_path / "sessions")
    monkeypatch.setattr(runtime, "sessions", store)
    default_session = SessionManager(tmp_path / "default.json")
    monkeypatch.setattr(runtime, "agent", SimpleNamespace(context_limit_small=5, session=default_session))
    monkeypatch.setattr(runtime, "multihop_agent", Mock())
    return store


@pytest.mark.asyncio
async def test_graph_commits_only_to_callers_session(sessions):
    alice = sessions.get("alice")
    alice.set_search_results([{"url": "https://example.org/previous"}], "old")
    alice.loaded_pages_cache[1] = {"content": "old"}
    alice.last_content["subject"] = "previous"

    def run(query, max_hops):
        assert runtime.agent_lock.locked()
        assert runtime.agent.session is alice
        return {"answer": "final answer [A]", "steps": max_hops, "search_queries": ["internal query"]}

    runtime.multihop_agent.query.side_effect = run
    request = QueryRequest(query="question", use_multihop=True, max_hops=2)
    result = await query_endpoint(request, principal_id="alice")
    assert result.steps == 2
    assert alice.last_full_response == result.answer == "final answer [A]"
    assert alice.conversation_history == [{"query": "question", "response": "final"}]
    assert not alice.last_search_results and not alice.loaded_pages_cache
    assert alice.last_content["subject"] is None
    assert not sessions.get("bob").conversation_history
    reloaded = SessionManager(alice.session_file)
    assert reloaded.load()
    assert reloaded.conversation_history == alice.conversation_history
    assert "internal query" not in alice.session_file.read_text()


@pytest.mark.asyncio
@pytest.mark.parametrize("reply", [
    {"answer": "private partial answer", "error": True},
    {"answer": "refusal", "refused": True},
    {"answer": " "}, {"answer": ["bad"]}, None,
])
async def test_unfinished_and_refused_calls_preserve_session(sessions, reply):
    session = sessions.get("alice")
    session.record_history("previous", "export", 3)
    before = session.snapshot()
    runtime.multihop_agent.query.return_value = reply
    result = await query_endpoint(QueryRequest(query="question", use_multihop=True), "alice")
    assert result.answer and "private partial" not in result.answer
    assert session.snapshot() == before


def test_empty_graph_fallback_records_single_turn(tmp_path):
    session = SessionManager(tmp_path / "session.json")
    def answer(query, use_tools):
        session.set_search_results([{"url": "https://example.org/fallback"}], query)
        session.record_history(query, "fallback answer", 200)
        return "fallback answer"

    graph = Mock()
    graph.query.return_value = {"answer": ["bad"]}
    agent = SimpleNamespace(session=session, query=answer)
    processor = AdaptiveQueryProcessor(agent, graph, AdaptiveHopManager(llm=None))
    result = processor.process_query("question", force_complexity="high")
    assert result["answer"] == "fallback answer"
    assert session.conversation_history == [{"query": "question", "response": "fallback answer"}]
    assert session.last_search_results == [{"url": "https://example.org/fallback"}]


@pytest.mark.asyncio
async def test_local_documents_bypass_graph_and_cache_even_when_forced(sessions):
    query = "Compare my documents with result 2"
    search = Mock()
    search.query.return_value = "local answer"
    graph = runtime.multihop_agent
    processor = AdaptiveQueryProcessor(search, graph, AdaptiveHopManager(llm=None))
    result = processor.process_query(query, force_complexity="high")
    assert result["metadata"]["attempts"] == 1
    assert needs_live_answer(query)
    search.query.assert_called_once_with(query, use_tools=True)
    runtime.agent.session = sessions.get("alice")
    runtime.agent.query = search.query
    response = await query_endpoint(QueryRequest(query=query, use_multihop=True), "alice")
    assert response.answer == "local answer"
    graph.query.assert_not_called()


@pytest.mark.asyncio
async def test_empty_collection_preserves_api_metadata_without_recording(sessions):
    runtime.multihop_agent.query.return_value = {"answer": "", "steps": 2}
    response = await query_endpoint(QueryRequest(query="review notes", use_multihop=True), "alice")
    assert response.answer == ""
    assert response.steps == 2
    assert sessions.get("alice").conversation_history == []


@pytest.mark.parametrize("busy", [True, False])
def test_response_tells_when_load_replaced_the_graph(tmp_path, monkeypatch, busy):
    graph = Mock()
    graph.query.return_value = {"answer": "graph answer"}
    manager = AdaptiveHopManager(llm=None)
    monkeypatch.setattr(manager, "check_resource_constraints", lambda: {"constrained": busy})
    agent = SimpleNamespace(session=SessionManager(tmp_path / "s.json"), query=Mock(return_value="quick answer"))
    result = AdaptiveQueryProcessor(agent, graph, manager).process_query("question", force_complexity="high")
    assert result["answer"] == ("quick answer" if busy else "graph answer")
    assert result["metadata"].get("degraded", False) is busy


@pytest.mark.asyncio
async def test_both_entry_points_hand_over_the_previous_turn(sessions):
    session = sessions.get("alice")
    session.record_history("Wer ist Kanzler?", "Merz", 100)
    session.save()
    turn = {"query": "Wer ist Kanzler?", "response": "Merz"}
    graph = runtime.multihop_agent
    graph.query.return_value = {"answer": "ok"}
    runtime.agent.depends_on_conversation = lambda query: True
    await query_endpoint(QueryRequest(query="Was verdient er?", use_multihop=True), "alice")
    assert graph.query.call_args.kwargs["previous_turn"] == turn

    session.clear_state()
    session.record_history("Wer ist Kanzler?", "Merz", 100)
    agent = SimpleNamespace(session=session, query=Mock(), depends_on_conversation=lambda query: True)
    AdaptiveQueryProcessor(agent, graph, AdaptiveHopManager(llm=None)).process_query(
        "Was verdient er?", force_complexity="high"
    )
    assert graph.query.call_args.kwargs["previous_turn"] == turn


@pytest.mark.parametrize(("question", "history", "tools"), [
    ("Wie alt ist er?", True, True),
    ("Wie alt ist er?", False, False),
    ("Wie viele Haustiere habe ich?", True, False),
])
def test_simple_looking_reference_may_use_tools(tmp_path, question, history, tools):
    session = SessionManager(tmp_path / "s.json")
    if history:
        session.record_history("Wer ist Kanzler?", "Merz", 100)
    agent = SimpleNamespace(
        session=session, query=Mock(return_value="answer"), depends_on_conversation=lambda query: history)
    manager = AdaptiveHopManager(llm=Mock(generate=Mock(return_value="LOW")))
    AdaptiveQueryProcessor(agent, None, manager).process_query(question, enable_escalation=False)
    agent.query.assert_called_once_with(question, use_tools=tools)


def test_agent_session_restores_the_previous_session_after_an_error():
    default, other = object(), object()
    agent = SimpleNamespace(session=default)
    with pytest.raises(RuntimeError), runtime.agent_session(agent, other):
        assert agent.session is other
        raise RuntimeError
    assert agent.session is default
