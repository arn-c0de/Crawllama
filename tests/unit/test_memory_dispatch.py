"""Memory surfaces share store methods and retain their own command permissions."""
from types import SimpleNamespace
from unittest.mock import Mock, call

import pytest
from fastapi import HTTPException

from api.routers.memory import _store_method
from core.agent import memory_forget
from core.memory import MemoryStore
from core.osint import OSINTQueryParser
from tools.osint_memory_ops import OSINTMemoryOpsMixin


@pytest.fixture
def tool(monkeypatch):
    ops = OSINTMemoryOpsMixin()
    ops.memory = Mock(spec=MemoryStore)
    monkeypatch.setattr(memory_forget.memory, "get_memory_store", lambda: ops.memory)
    return ops


@pytest.mark.parametrize("kind", ["email", "phone", "ip", "username", "domain", "note"])
def test_store_methods_and_aliases(tool, kind):
    store = tool.memory
    plural = kind + "s"
    remember = store.add_note if kind == "note" else getattr(store, "remember_" + kind)
    forget = getattr(store, "forget_" + kind)
    recall = getattr(store, "get_all_" + plural)
    recall.return_value = []
    remember.return_value = forget.return_value = True
    for alias in (kind, plural):
        assert _store_method(store, "remember", alias) is remember
        assert _store_method(store, "recall", alias) is recall
        assert _store_method(store, "forget", alias) is forget
        parsed = OSINTQueryParser().parse("recall " + alias)
        assert tool._handle_recall(parsed)["data"] == {plural: []}
    assert recall.call_count == 2

    parsed = OSINTQueryParser().parse(f"remember {kind}:value")
    assert tool._handle_remember(parsed)["success"]
    remember.assert_called_once_with("value")
    parsed = OSINTQueryParser().parse(f"forget {kind}:value")
    assert tool._handle_forget(parsed)["success"]
    forget.assert_called_once_with("value")

    store.reset_mock()
    message = memory_forget.process_forget_command(plural, "value")[-1]
    if kind in {"domain", "note"}:
        assert "memory tool or API" in message
        assert not store.method_calls
    else:
        forget.assert_called_once_with("value")
    memory_forget.process_forget_command("category", kind)
    store.clear_category.assert_called_once_with(plural)


def test_agent_category_aliases_are_local_to_the_agent(tool):
    memory_forget.process_forget_command("category", "Notizen")
    assert tool.memory.method_calls == [call.clear_category("notes")]
    with pytest.raises(HTTPException):
        _store_method(tool.memory, "forget", "Notizen")


def test_unknown_categories_and_actions_never_reach_the_store(tool):
    parsed = SimpleNamespace(remember_type="unknown", remember_value="x", forget_type="unknown", forget_value="x")
    assert not tool._handle_remember(parsed)["success"]
    assert not tool._handle_forget(parsed)["success"]
    parsed.forget_type = "category"
    assert not tool._handle_forget(parsed)["success"]
    memory_forget.process_forget_command("unknown", "x")
    memory_forget.process_forget_command("category", "unknown")
    for action, category in [("forget", "unknown"), ("clear_all", "email")]:
        with pytest.raises(HTTPException) as exc:
            _store_method(tool.memory, action, category)
        assert exc.value.status_code == 400
    assert not tool.memory.method_calls


@pytest.mark.parametrize("query", ["forget domain:example.org", "Forget note: private text"])
def test_unsupported_agent_deletion_stays_local(make_agent, monkeypatch, query):
    from core.agent.intents import SessionRoute, session_route

    store = Mock()
    monkeypatch.setattr(memory_forget.memory, "get_memory_store", store)
    agent = make_agent(cache=Mock())
    agent.tools_flow = Mock()
    assert session_route(query) == SessionRoute.MEMORY
    assert "memory tool or API" in agent.query(query)
    store.assert_not_called()
    assert not agent.llm.method_calls
    assert not agent.tools_flow.method_calls
    assert not agent.cache.method_calls
    assert not agent.session.conversation_history
