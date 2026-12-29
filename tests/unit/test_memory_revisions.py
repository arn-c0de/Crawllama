"""Disk failures, shared API memory and external replacements."""
from copy import deepcopy
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from api import runtime
from api.sessions import PrincipalSessions
from cli import commands
from core.agent.agent import SearchAgent
from core.agent.memory_forget import process_forget_command
from core.agent.session import SessionManager
from core.memory.store import MemoryStore, get_memory_store, use_memory_store
from tools.osint_memory_ops import OSINTMemoryOpsMixin


def test_alternating_workers_refresh_legacy_store_under_lock(tmp_path, monkeypatch):
    path = str(tmp_path / "memory.json")
    first, second = MemoryStore(path), MemoryStore(path)
    monkeypatch.setattr(runtime, "sessions", PrincipalSessions(tmp_path / "sessions"))
    for number, store in enumerate((first, second, first, second)):
        monkeypatch.setattr(runtime, "memory_store", store)
        with runtime.principal_memory("dev"):
            assert get_memory_store() is store
            assert len(store.get_all_notes()) == number
            assert store.add_note(str(number))
    assert [row["text"] for row in MemoryStore(path).get_all_notes()] == ["0", "1", "2", "3"]


def test_stale_write_is_refused_and_deletion_cannot_resurrect_notes(tmp_path):
    path = tmp_path / "memory.json"
    first, second = MemoryStore(str(path)), MemoryStore(str(path))
    assert first.add_note("initial")
    assert not second.add_note("stale")
    second.refresh_if_changed()
    assert second.add_note("fresh")
    path.unlink()
    assert not second.add_note("recreate")
    second.refresh_if_changed()
    assert second.get_all_notes() == []
    assert second.add_note("new")
    first.refresh_if_changed()
    assert [row["text"] for row in first.get_all_notes()] == ["new"]


@pytest.mark.parametrize("invalid", ['{"notes":[null]}', '{', '{"notes": "wrong"}'])
def test_unreadable_external_update_cannot_be_overwritten(tmp_path, invalid):
    path = tmp_path / "memory.json"
    store = MemoryStore(str(path))
    assert store.add_note("saved")
    path.write_text(invalid)
    with pytest.raises(OSError, match="refresh"):
        store.refresh_if_changed()
    assert not store.clear_all()
    assert path.read_text() == invalid
    path.write_text('{"notes":[{"text":"repaired"}]}')
    store.refresh_if_changed()
    assert store.get_all_notes() == [{"text": "repaired"}]


def test_repeated_recovery_keeps_both_corrupt_files(tmp_path):
    path = tmp_path / "memory.json"
    for broken in ("{one", "{two"):
        path.write_text(broken)
        assert not MemoryStore(str(path)).get_all_notes()
    assert {file.read_text() for file in tmp_path.glob("memory.json.corrupt*")} == {"{one", "{two"}


def test_backup_failure_preserves_source(tmp_path, monkeypatch):
    path = tmp_path / "memory.json"
    path.write_text("{broken")
    monkeypatch.setattr("core.memory.persistence.os.replace", Mock(side_effect=PermissionError))
    with pytest.raises(PermissionError):
        MemoryStore(str(path))
    assert path.read_text() == "{broken"


def test_failed_nested_update_leaves_metadata_untouched(tmp_path, monkeypatch):
    store = MemoryStore(str(tmp_path / "memory.json"))
    assert store.remember_email("test@example.org")
    assert store.update_email_breach_info("test@example.org", {"pwned": True})
    before = deepcopy(store.data)
    monkeypatch.setattr(store, "_write_data", Mock(side_effect=OSError))
    assert not store.update_email_breach_info("test@example.org", {"pwned": False})
    assert store.data == before == MemoryStore(store.memory_file).data


def test_failed_serialization_keeps_original_and_cleans_temp_file(tmp_path):
    store = MemoryStore(str(tmp_path / "memory.json"))
    assert not store.add_note("cannot serialize", metadata={"invalid": object()})
    assert not store.get_all_notes()
    assert not list(tmp_path.glob("*.tmp"))
    assert store.add_note("next write")
    assert MemoryStore(store.memory_file).data == store.data


def test_clear_failure_preserves_conversation_and_reports_failure(tmp_path, monkeypatch):
    store = MemoryStore(str(tmp_path / "memory.json"))
    assert store.add_note("existing")
    monkeypatch.setattr(store, "_write_data", Mock(side_effect=OSError))
    agent = SearchAgent.__new__(SearchAgent)
    agent.config = {"memory": {"auto_clear_on_clear": True}}
    agent.cache = Mock()
    agent.session = SessionManager(tmp_path / "session.json")
    agent.session.record_history("previous", "answer", 10)
    printed = Mock()
    monkeypatch.setattr(commands.console, "print", printed)
    monkeypatch.setattr(commands.console, "clear", Mock())
    with use_memory_store(lambda: store):
        assert commands._handle_interactive_command(agent, "clear-all") == "handled"
        assert "could not finish" in printed.call_args.args[0]
        assert "Could not clear" in process_forget_command("all", "")[-1]
    assert agent.session.last_full_response == "answer"
    agent.cache.clear.assert_not_called()
    tool = OSINTMemoryOpsMixin()
    tool.memory = store
    result = tool._handle_forget(SimpleNamespace(forget_type="all", forget_value=None))
    assert not result["success"] and "Could not clear" in result["message"]
    result = tool._handle_remember(SimpleNamespace(remember_type="note", remember_value="test"))
    assert not result["success"] and "Could not save" in result["message"]


def test_clear_all_only_clears_each_store_once(tmp_path, monkeypatch):
    store = MemoryStore(str(tmp_path / "memory.json"))
    assert store.add_note("existing")
    agent = SearchAgent.__new__(SearchAgent)
    agent.config = {"memory": {"auto_clear_on_clear": True}}
    agent.cache = Mock()
    agent.cache.clear.return_value = 4
    agent.session = SessionManager(tmp_path / "session.json")
    monkeypatch.setattr(commands.console, "clear", Mock())
    monkeypatch.setattr(store, "clear_all", Mock(wraps=store.clear_all))
    with use_memory_store(lambda: store):
        commands._cmd_clear_all(agent)
    store.clear_all.assert_called_once()
    agent.cache.clear.assert_called_once()
    assert not MemoryStore(store.memory_file).get_all_notes()


def test_external_change_during_memory_serialization_wins(tmp_path, monkeypatch):
    import json

    path = tmp_path / "memory.json"
    store = MemoryStore(str(path))
    assert store.add_note("initial")
    original = store.data
    dump = json.dump

    def replace(*args, **kwargs):
        dump(*args, **kwargs)
        path.write_text('{"notes":[{"text":"external"}]}')

    monkeypatch.setattr(json, "dump", replace)
    assert not store.add_note("stale")
    assert store.data is original
    assert not list(tmp_path.glob("*.tmp"))
    store.refresh_if_changed()
    assert [row["text"] for row in store.get_all_notes()] == ["external"]


def test_export_cannot_replace_active_memory(tmp_path):
    path = tmp_path / "memory.json"
    store = MemoryStore(str(path))
    assert store.add_note("saved")
    before = path.read_bytes()
    assert not store.export_to_json(str(path))
    assert path.read_bytes() == before
    assert store.add_note("next")
