"""Restoring an untrusted JSON session keeps only usable state."""

import json

import pytest

from core.agent.session import SessionManager
from core.agent.session_restore import restore_session


def test_session_context_redacts_credentials_before_storing_excerpts(tmp_path):
    session = SessionManager(tmp_path / "session.json")
    address = "https://account:fixture-secret@example.org/?sig=fixture-signature"
    session.record_history(address, f"See {address}", 25)
    assert session.save()
    payload = session.session_file.read_text()
    assert json.loads(payload)["conversation_history"] == [{
        "query": "https://example.org/?sig=***REDACTED***",
        "response": "See https://example.org/?",
    }]
    assert "fixture-secret" not in payload
    assert "fixture-signature" not in payload


@pytest.mark.parametrize("raw", ["{", "null", "[]"])
def test_failed_load_keeps_active_conversation(tmp_path, raw):
    session = SessionManager(tmp_path / "session.json")
    session.record_history("previous", "full answer", 4)
    session.session_file.write_text(raw)
    assert not session.load()
    assert session.last_full_response == "full answer"
    assert session.conversation_history == [{"query": "previous", "response": "full"}]


def test_successful_load_forgets_previous_export(tmp_path):
    session = SessionManager(tmp_path / "session.json", cache_namespace="alice")
    session.record_history("other", "private answer", 5)
    session.session_file.write_text('{"last_search_query":"new"}')
    assert session.load()
    assert session.last_search_query == "new"
    assert session.last_full_response == ""
    assert session.cache_namespace == "alice"


def test_recover_valid_fields_and_newest_valid_history():
    data = {
        "conversation_history": [
            {"query": "first", "response": "one"},
            {"query": "second", "response": "two"},
            {"query": [], "response": "three"},
        ],
        "last_content": {"subject": "topic", "summary": [], "unknown": "value"},
        "last_search_query": 42,
    }
    restored = restore_session(data, max_history=1, max_pages=3)
    assert restored.last_content == {"subject": "topic", "summary": None, "type": None}
    assert restored.last_search_query == ""
    assert restored.conversation_history == [{"query": "second", "response": "two"}]


def test_compaction_tracks_original_numbers_and_skips_malformed_pages():
    data = {
        "last_search_results": [{"url": "a"}, {"url": 2}, {"url": "c"}, {"url": "d"}],
        "loaded_pages_cache": {
            "1": {"title": "missing content"},
            "2": {"content": "wrong source"},
            "3": {"content": "source c"},
            "4": {"content": "source d", "cached_at": 1},
        },
    }
    restored = restore_session(data, max_history=1, max_pages=3)
    assert restored.loaded_pages_cache == {2: {"content": "source c"}}
    assert restored.last_search_results[1] == {"url": "c"}


def test_result_cap_and_disabled_cache():
    data = {
        "last_search_results": [{"title": str(i)} for i in range(60)],
        "loaded_pages_cache": {"1": {"content": "ignore"}},
    }
    restored = restore_session(data, max_history=0, max_pages=0)
    assert len(restored.last_search_results) == 50
    assert restored.loaded_pages_cache == {}


def test_snapshot_isolates_nested_metadata_across_repeated_rollbacks(tmp_path):
    session = SessionManager(tmp_path / "session.json")
    session.set_search_results([{"url": "a", "metadata": {"tags": ["original"]}}], "q")
    session.loaded_pages_cache[1] = {"content": "page", "links": ["a"]}
    snapshot = session.snapshot()

    for _ in range(2):
        session.last_search_results[0]["metadata"]["tags"].append("temporary")
        session.loaded_pages_cache[1]["links"].clear()
        session.restore(snapshot)
        assert session.last_search_results[0]["metadata"]["tags"] == ["original"]
        assert session.loaded_pages_cache[1]["links"] == ["a"]
