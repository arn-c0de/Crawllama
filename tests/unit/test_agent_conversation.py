"""Session context and response caching across consecutive agent queries."""
from unittest.mock import Mock

import pytest

from core.agent.constants import EMPTY_ANSWER_NOTICE
from core.agent.followups import is_likely_followup, mentions_name, recent_names
from core.agent.response_cache import needs_live_answer, response_key
from core.agent.session import SessionManager


def test_recent_names_keep_order_and_respect_limits():
    history = [
        {"query": "Old Name"},
        {"response": "Ada Lovelace, Grace Hopper"},
        {"query": "Ada Lovelace"},
        {"response": "Alan Turing"},
    ]
    assert recent_names(history, ["Grace Hopper"]) == ["Ada Lovelace", "Alan Turing"]


def test_followup_with_and_without_context():
    question = "Wann wurde Ada zum ersten Mal erwähnt?"
    assert not is_likely_followup(question)
    assert mentions_name(question, ["Ada Lovelace"])
    assert is_likely_followup("Wie hat sie den Algorithmus beschrieben?")
    assert is_likely_followup("Und dann?")
    assert not is_likely_followup("Suche nach Rechenmaschinen")


@pytest.mark.parametrize("query", ["Was hast du gespeichert?", "remember this", "latest research", "Nachrichten"])
def test_live_queries_bypass_cache(query):
    assert needs_live_answer(query)


def test_literal_prefix_cannot_collide_with_direct_mode_or_session_key():
    model = ("ollama", "qwen3:8b")
    direct = response_key("hello", None, False, model)
    assert response_key("[direct] hello", None, True, model) != direct
    scoped = response_key("hello", "alice", True, model)
    assert response_key(scoped, None, True, model) != scoped


@pytest.fixture
def agent(make_agent):
    obj = make_agent(cache=Mock(), history_chars=5)
    obj.tools_flow = Mock()
    obj._dispatch_query = Mock(return_value="fresh answer")
    return obj


def test_cached_response_updates_history_and_export_without_refreshing_ttl(agent):
    agent.cache.get.return_value = "cached answer"
    assert agent.query("hello") == "cached answer"
    agent._dispatch_query.assert_not_called()
    agent.cache.set.assert_not_called()
    assert agent.session.last_full_response == "cached answer"
    restored = SessionManager(agent.session.session_file)
    assert restored.load()
    assert restored.conversation_history == [{"query": "hello", "response": "cache"}]
    assert agent.query("Und dann?") == "fresh answer"
    agent.cache.get.assert_called_once()
    agent.cache.set.assert_not_called()


@pytest.mark.parametrize("bad", [{"content": "page"}, "   ", EMPTY_ANSWER_NOTICE, None])
def test_unusable_cache_entry_is_replaced(agent, bad):
    agent.cache.get.return_value = bad
    assert agent.query("hello") == "fresh answer"
    agent.cache.set.assert_called_once_with(response_key("hello", None, True, ("ollama", "qwen3:8b")), "fresh answer")


def test_cache_failures_do_not_drop_a_successful_turn(agent):
    agent.cache.get.side_effect = OSError("read failed")
    agent.cache.set.side_effect = OSError("write failed")
    assert agent.query("hello") == "fresh answer"
    agent._dispatch_query.assert_called_once()
    assert not agent.last_query_cached
    restored = SessionManager(agent.session.session_file)
    assert restored.load()
    assert restored.conversation_history == [{"query": "hello", "response": "fresh"}]


@pytest.mark.parametrize(("question", "expected"), [
    ("Wie viele Haustiere habe ich insgesamt?", True),
    ("Weißt du noch, wie viele Katzen ich habe?", True),
    ("In welcher Stadt wohne ich eigentlich gerade?", True),
    ("Wann genau startet denn mein neues Projekt?", True),
    ("How many pets do I have in total?", True),
    ("What did I say about the project?", True),
    ("Wie installiere ich Python unter Ubuntu Linux?", False),
    ("How do I install Python on Ubuntu?", False),
    ("Wie viele Kontinente gibt es insgesamt auf Erden?", False),
    ("Wann wurde das Brandenburger Tor in Berlin gebaut?", False),
    ("Kannst du das bitte noch einmal genauer erklären?", True),
])
def test_questions_about_the_user_need_the_conversation(question, expected):
    assert is_likely_followup(question) is expected
