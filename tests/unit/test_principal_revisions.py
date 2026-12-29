"""Simulate serialized requests handled by independent API worker caches."""

import os

import pytest

from api.sessions import PrincipalSessions


def test_alternating_workers_preserve_all_saved_turns(tmp_path):
    first, second = PrincipalSessions(tmp_path), PrincipalSessions(tmp_path)
    second.get("alice")
    for number, store in enumerate((first, second, first), 1):
        session = store.get("alice")
        session.record_history(str(number), f"complete answer {number}", context_limit=4)
        assert session.save()
        assert store.get("alice").last_full_response == f"complete answer {number}"
    latest = second.get("alice")
    assert [row["query"] for row in latest.conversation_history] == ["1", "2", "3"]
    assert latest.last_full_response == ""


def test_deletion_clears_all_cached_state(tmp_path):
    first, second = PrincipalSessions(tmp_path), PrincipalSessions(tmp_path)
    session = first.get("alice")
    session.record_history("previous", "private answer", 2)
    session.set_search_results([{"url": "https://example.org"}], "query")
    session.loaded_pages_cache[1] = {"content": "private"}
    assert session.save()
    second.get("alice").session_file.unlink()
    refreshed = first.get("alice")
    assert not refreshed.conversation_history and not refreshed.last_full_response
    assert not refreshed.last_search_results and not refreshed.loaded_pages_cache
    assert refreshed.cache_namespace == session.session_file.stem
    refreshed.record_history("new", "unsaved", 2)
    assert first.get("alice").last_full_response == "unsaved"


def test_replacement_same_size_and_timestamp_is_detected(tmp_path):
    store = PrincipalSessions(tmp_path)
    path = store.session_file("alice")
    path.write_text('{"last_search_query":"old"}')
    assert store.get("alice").last_search_query == "old"
    stamp = path.stat().st_mtime_ns
    replacement = tmp_path / "replacement"
    replacement.write_text('{"last_search_query":"new"}')
    os.utime(replacement, ns=(stamp, stamp))
    replacement.replace(path)
    assert store.get("alice").last_search_query == "new"


def test_failed_refresh_never_serves_or_overwrites_stale_state(tmp_path):
    store = PrincipalSessions(tmp_path)
    session = store.get("alice")
    session.record_history("private", "old", 4)
    assert session.save()
    session.session_file.write_text("{bad")
    for worker in (store, PrincipalSessions(tmp_path)):
        with pytest.raises(OSError, match="refresh"):
            worker.get("alice")
    assert session.session_file.read_text() == "{bad"
    session.session_file.write_text('{"last_search_query":"recovered"}')
    assert store.get("alice").last_search_query == "recovered"
    assert not store.get("alice").conversation_history


@pytest.mark.parametrize("limit", [0, -1])
def test_nonpositive_cache_limit_uses_disk_only(tmp_path, limit):
    store = PrincipalSessions(tmp_path, max_sessions=limit)
    session = store.get("alice")
    session.record_history("first", "answer", 4)
    assert session.save()
    restored = store.get("alice")
    assert restored is not session
    assert restored.conversation_history == [{"query": "first", "response": "answ"}]
