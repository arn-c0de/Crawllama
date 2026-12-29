"""Session edits across independent processes, concurrent clients and failed I/O."""

import json
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import Barrier
from unittest.mock import Mock

import pytest
from fastapi import HTTPException

from api.routers import session as routes
from cli import commands
from core.agent import SearchAgent
from core.agent import session as module
from core.agent.session import SessionManager
from utils.private_files import RevisionConflict


@pytest.fixture
def session(tmp_path):
    manager = SessionManager(tmp_path / "session.json")
    manager.record_history("local", "private answer", 3)
    assert manager.save()
    return manager


def agent_for(manager):
    agent = SearchAgent.__new__(SearchAgent)
    agent.config = {}
    agent.session = manager
    agent.cache = Mock()
    agent.clear_memory = Mock(return_value=4)
    return agent


@pytest.mark.parametrize("existing", [True, False])
def test_one_writer_wins_and_the_other_can_reload(tmp_path, existing):
    path = tmp_path / "session.json"
    if existing:
        path.write_text('{"last_search_query":"initial"}')
    gate = Barrier(2)

    def save(name):
        manager = SessionManager(path)
        if existing:
            assert manager.load()
        manager.record_history(name, "answer", 4)
        gate.wait(timeout=5)
        return manager.save(), manager

    with ThreadPoolExecutor(max_workers=2) as pool:
        outcomes = list(pool.map(save, ["first", "second"]))
    (failed, loser), (saved, winner) = sorted(outcomes, key=lambda pair: pair[0])
    assert saved and not failed
    assert loser.save_conflict and loser.last_full_response == "answer"
    assert loser.load() and not loser.save_conflict
    assert loser.conversation_history == winner.conversation_history
    assert loser.save()


def test_child_process_cannot_acquire_session_lock(session):
    script = """
import sys
from filelock import FileLock, Timeout
try:
    with FileLock(sys.argv[1] + '.lock', timeout=0):
        sys.exit(1)
except Timeout:
    pass
"""
    with session._edit():
        subprocess.run([sys.executable, "-c", script, str(session.session_file)], check=True, timeout=10)


def test_external_deletion_cannot_be_undone_by_autosave(session):
    session.session_file.unlink()
    assert not session.save() and session.save_conflict
    assert not session.session_file.exists()
    session.refresh_if_changed()
    assert not session.save_conflict and not session.last_full_response
    assert session.save()


def test_stale_clear_does_not_touch_memory_or_cache(session):
    agent = agent_for(session)
    newer = SessionManager(session.session_file)
    assert newer.load() and newer.save()
    before = session.snapshot()
    with pytest.raises(RevisionConflict):
        agent.clear_session(clear_memory=True)
    agent.clear_memory.assert_not_called()
    agent.cache.clear.assert_not_called()
    assert session.snapshot() == before and session.session_file.exists()


def test_clear_detects_replacement_during_memory_cleanup(session):
    def replace():
        session.session_file.write_text('{"last_search_query":"new"}')
        return 2

    with pytest.raises(RevisionConflict):
        session.clear(replace)
    assert session.last_full_response == "private answer"
    assert session.load() and session.last_search_query == "new"


def test_failed_delete_preserves_live_state_and_cache(session, monkeypatch):
    agent = agent_for(session)
    original = Path.unlink

    def unlink(path, **kwargs):
        if path == session.session_file:
            raise PermissionError
        return original(path, **kwargs)

    monkeypatch.setattr(Path, "unlink", unlink)
    before = session.snapshot()
    with pytest.raises(PermissionError):
        agent.clear_session()
    assert session.snapshot() == before
    agent.cache.clear.assert_not_called()


def test_clear_resets_references_and_allows_new_save(session):
    history = session.conversation_history
    stats = session.clear(lambda: 4)
    assert stats["memory_entries"] == 4 and stats["conversation_entries"] == 1
    assert history is session.conversation_history and not history
    assert not session.session_file.exists()
    assert session.save()


@pytest.mark.parametrize("raw", [
    '{"last_search_query":"a","last_search_query":"b"}',
    '{"last_content":{"text":"a","text":"b"}}',
    '{"last_search_results":[NaN]}',
    '{"conversation_history":[1e999]}',
    '{"llm":{"model":"other"}}',
    'null', '[1]', '{',
])
def test_unreadable_document_is_never_adopted_or_overwritten(session, raw):
    before = session.snapshot()
    session.session_file.write_text(raw)
    assert not session.load()
    assert session.snapshot() == before
    assert not session.save()
    assert session.session_file.read_text() == raw


def test_bom_and_partial_legacy_session(session):
    session.session_file.write_text('{"last_search_query":"älter"}', encoding="utf-8-sig")
    assert session.load() and session.last_search_query == "älter"
    assert session.save()


@pytest.mark.parametrize("value", [float("nan"), float("inf"), object()])
def test_invalid_output_leaves_original_file_and_no_temp_files(session, value):
    before = session.session_file.read_bytes()
    session.last_search_results = [{"score": value}]
    assert not session.save() and not session.save_conflict
    assert session.session_file.read_bytes() == before
    assert not list(session.session_file.parent.glob("*.tmp"))


def test_external_write_during_serialization_is_preserved(session, monkeypatch):
    dump = json.dump

    def replace(*args, **kwargs):
        dump(*args, **kwargs)
        session.session_file.write_text('{"last_search_query":"external"}')

    monkeypatch.setattr(json, "dump", replace)
    assert not session.save() and session.save_conflict
    assert session.load() and session.last_search_query == "external"


def test_replacement_during_load_keeps_export_text(session, monkeypatch):
    read = module.read_private_json

    def replace(path, **kwargs):
        result = read(path, **kwargs)
        path.unlink()
        return result

    monkeypatch.setattr(module, "read_private_json", replace)
    assert not session.load()
    assert session.last_full_response == "private answer"


def test_symlink_cannot_redirect_deletion(session):
    other = session.session_file.with_suffix(".other")
    session.session_file.rename(other)
    session.session_file.symlink_to(other)
    assert not session.load()
    assert not session.save()
    with pytest.raises(OSError):
        session.clear()
    assert other.exists() and session.session_file.is_symlink()


@pytest.mark.asyncio
@pytest.mark.parametrize("endpoint", [routes.save_session, routes.clear_session])
async def test_api_conflict_inside_bound_principal_session(session, monkeypatch, endpoint):
    agent = agent_for(SessionManager(session.session_file))
    monkeypatch.setattr(routes.runtime, "agent", agent)

    async def dispatch(operation, *, principal_id):
        assert principal_id == "alice"
        original = agent.session
        agent.session = session
        try:
            session.session_file.write_text('{"last_search_query":"new"}')
            return operation()
        finally:
            agent.session = original

    monkeypatch.setattr(routes.runtime, "run_agent_operation", dispatch)
    with pytest.raises(HTTPException) as exc:
        await endpoint("alice")
    assert exc.value.status_code == 409
    assert str(session.session_file) not in exc.value.detail


@pytest.mark.parametrize("command", ["save", "clear"])
def test_cli_conflict_explains_recovery(session, monkeypatch, command):
    console = Mock()
    monkeypatch.setattr(commands, "console", console)
    session.session_file.write_text('{"last_search_query":"new"}')
    assert commands._handle_interactive_command(agent_for(session), command) == "handled"
    assert "/load" in console.print.call_args.args[0]


def test_interactive_answer_warns_when_autosave_conflicts(session, monkeypatch):
    import main

    agent = agent_for(session)
    agent.enable_web = False
    session.session_file.unlink()
    assert not session.save()
    monkeypatch.setattr(main, "_route_query", lambda *_: {"answer": "local answer"})
    monkeypatch.setattr(main, "console", Mock())
    show = Mock()
    monkeypatch.setattr(main, "_show_session_conflict", show)
    main._process_interactive_query(agent, None, "query")
    show.assert_called_once()
    main.console.print.assert_called_once()
