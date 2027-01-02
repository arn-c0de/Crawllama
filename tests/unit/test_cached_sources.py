"""An answer and its numbered sources must travel through the cache together."""
from unittest.mock import Mock

import pytest

from core.agent.response_cache import cache_entry, restore_answer
from core.agent.session import SessionManager
from core.cache import CacheManager
from core.llm_client import OllamaClient

QUESTION = "explain how maple trees produce their sap"
ANSWER = "The second study [2] describes the process."
SOURCES = [
    {"url": "https://example.org/a", "title": "first", "snippet": "sap"},
    {"url": "https://example.org/b", "title": "second", "snippet": "maple"},
]


@pytest.fixture
def agent(tmp_path, make_agent):
    agent = make_agent(cache=CacheManager(str(tmp_path / "cache")))
    agent.tools_flow = Mock()
    return agent


@pytest.mark.parametrize("disk", [False, True])
def test_cached_search_restores_numbered_sources_and_discards_other_pages(agent, disk):
    def search(query):
        agent.session.set_search_results([row.copy() for row in SOURCES], "maple sap")
        return ANSWER

    agent.tools_flow.query_with_tools.side_effect = search
    assert agent.query(QUESTION) == ANSWER
    assert agent.last_query_cached is False
    agent.session.last_search_results[1]["title"] = "modified"
    agent.session.set_search_results([{"url": "https://example.org/other"}], "unrelated")
    agent.session.loaded_pages_cache[1] = {"content": "unrelated"}
    if disk:
        agent.cache = CacheManager(str(agent.cache.cache_dir))

    assert agent.query(QUESTION) == ANSWER
    assert agent.last_query_cached is True
    agent.tools_flow.query_with_tools.assert_called_once()
    assert agent.session.last_search_results == SOURCES
    assert agent.session.loaded_pages_cache == {}
    assert agent.session.last_search_query == "maple sap"
    restored = SessionManager(agent.session.session_file)
    assert restored.load()
    assert restored.last_search_results == SOURCES
    assert agent.query("<quelle 2") == "[2] second - https://example.org/b"
    assert not agent.last_query_cached


def test_plain_answer_does_not_replace_search_or_keep_hit_flag_on_rejection(agent):
    agent.session.set_search_results(SOURCES, "maple sap")
    agent.tools_flow.query_with_tools.return_value = "plain answer"
    agent.query(QUESTION)
    agent.session.set_search_results([], "other")
    assert agent.query(QUESTION) == "plain answer"
    assert agent.last_query_cached
    assert agent.session.last_search_query == "other"
    assert agent.query("").startswith("Invalid input:")
    assert not agent.last_query_cached


@pytest.mark.parametrize("broken", [None, {"url": ""}, {"url": 5}, {"url": "ok", "snippet": []}])
def test_malformed_snapshot_cannot_renumber_sources(agent, broken):
    agent.session.set_search_results(SOURCES, "previous")
    entry = {"answer": ANSWER, "search_query": "new", "sources": [broken, SOURCES[1]]}
    assert restore_answer(entry, agent.session) is None
    assert agent.session.last_search_query == "previous"
    assert agent.session.last_search_results == SOURCES


def test_failed_search_does_not_cache_fallback_answer(agent):
    assert cache_entry("no hits", agent.session, searched=True) is None


def test_cached_source_metadata_is_isolated_from_session_mutation(agent):
    agent.session.set_search_results([{**SOURCES[0], "private": "omit"}], "sap")
    entry = cache_entry(ANSWER, agent.session, searched=True)
    assert entry["sources"] == SOURCES[:1]
    assert restore_answer(entry, agent.session) == ANSWER
    agent.session.last_search_results[0]["title"] = "modified"
    assert entry["sources"] == SOURCES[:1]


def test_name_hints_keep_tool_answers_out_of_shared_cache(agent):
    agent.session.record_history("previous", "Ada Lovelace", 500)
    assert not agent._cache_policy(QUESTION, True, False)[0]
    assert agent._cache_policy(QUESTION, False, False)[0]


def test_adaptive_retry_discards_sources_pages_and_export_from_failed_turn(agent):
    from core.adaptive_hops import AdaptiveHopManager
    from core.adaptive_integration import AdaptiveQueryProcessor

    session = agent.session
    session.set_search_results(SOURCES, "maple sap")
    session.record_history("previous", "complete previous answer", 5)
    session.loaded_pages_cache[1] = {"content": "previous page"}
    previous = session.snapshot()

    def weak_answer(query):
        session.set_search_results([{"url": "https://example.org/unrelated"}], "unrelated")
        session.loaded_pages_cache[1] = {"content": "unrelated"}
        session.last_content["subject"] = "unrelated"
        return "weak"

    agent.tools_flow.query_with_tools.side_effect = weak_answer
    multi = Mock()
    def retry(query, max_hops):
        # The discarded turn must already be gone before the graph runs.
        assert session.snapshot() == previous
        disk = SessionManager(session.session_file)
        assert disk.load()
        assert disk.last_search_results == SOURCES
        assert disk.loaded_pages_cache == previous.loaded_pages_cache
        assert disk.conversation_history == previous.conversation_history
        return {"answer": "stronger answer", "confidence": 0.9}

    multi.query.side_effect = retry
    processor = AdaptiveQueryProcessor(agent, multi, AdaptiveHopManager(llm=None))
    result = processor.process_query(QUESTION, force_complexity="mid")
    assert result["answer"] == "stronger answer"
    assert session.last_full_response == "stronger answer"
    assert session.conversation_history == [
        *previous.conversation_history, {"query": QUESTION, "response": "stronger answer"}
    ]
    assert session.last_search_results == []
    assert session.loaded_pages_cache == {}
    disk = SessionManager(session.session_file)
    assert disk.load()
    assert disk.conversation_history == session.conversation_history
    assert disk.last_search_results == []


@pytest.mark.parametrize("tools", [True, False])
def test_cache_follows_active_provider_and_model_across_restarts(make_agent, tmp_path, tools):
    def ask(provider, model, answer):
        agent = make_agent(provider=provider, model=model, cache=CacheManager(str(tmp_path / "cache")))
        agent._dispatch_query = Mock(return_value=answer)
        # A settings edit alone must not change the active cache identity.
        agent.config["llm"].update(provider="pending", model="pending")
        result = agent.query(QUESTION, use_tools=tools)
        return result, agent.last_query_cached, agent._dispatch_query.call_count

    assert ask("ollama", "qwen3:8b", "first") == ("first", False, 1)
    assert ask("OLLAMA", "qwen3:8b", "unused") == ("first", True, 0)
    assert ask("ollama", "llama3:8b", "second") == ("second", False, 1)
    assert ask("groq", "llama3:8b", "third") == ("third", False, 1)


def test_cache_follows_the_active_answer_review_policy(make_agent, tmp_path):
    cache_dir = str(tmp_path / "cache")
    permissive = make_agent(llm=OllamaClient(), cache=CacheManager(cache_dir))
    permissive._dispatch_query = Mock(return_value="unchecked answer")
    assert permissive.query(QUESTION, use_tools=False) == "unchecked answer"

    client = OllamaClient()
    client.enable_hallucination_detection({"warning_mode": "block"})
    checked = make_agent(llm=client, cache=CacheManager(cache_dir))
    checked._dispatch_query = Mock(return_value="checked answer")
    assert checked.query(QUESTION, use_tools=False) == "checked answer"
    assert not checked.last_query_cached
    assert checked.query(QUESTION, use_tools=False) == "checked answer"
    assert checked.last_query_cached
    checked._dispatch_query.assert_called_once()


@pytest.mark.parametrize(("setting", "value"), [
    ("region", "us-en"), ("safesearch", "strict"), ("ranking_profile", "osint"),
    ("provider", "brave"), ("fallback_providers", []), ("max_results", 4),
    ("session_max_results", 3), ("context_max_results", 4), ("max_snippet_chars", 10),
])
def test_changed_search_preferences_do_not_replay_an_old_answer(agent, setting, value):
    agent.tools_flow.query_with_tools.side_effect = ["first", "new"]
    direct_key = agent._cache_policy(QUESTION, False, False)[1]
    assert agent.query(QUESTION) == "first"
    assert agent.query(QUESTION) == "first" and agent.last_query_cached
    agent.config["search"] = {setting: value}
    assert agent.query(QUESTION) == "new" and not agent.last_query_cached
    assert agent._cache_policy(QUESTION, False, False)[1] == direct_key
    agent.config["search"] = {}
    assert agent.query(QUESTION) == "first" and agent.last_query_cached
