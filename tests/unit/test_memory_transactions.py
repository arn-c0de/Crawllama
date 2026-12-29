"""Concurrent startup, recovery, imports and commits on a shared memory file."""

import json
import subprocess
import sys
from pathlib import Path
from unittest.mock import Mock

import pytest
from filelock import FileLock

from core.memory import export, persistence
from core.memory.store import MemoryStore
from utils.private_files import RevisionConflict


@pytest.fixture
def store(tmp_path):
    instance = MemoryStore(str(tmp_path / "memory.json"))
    assert instance.add_note("existing")
    return instance


@pytest.mark.parametrize("merge", [True, False])
@pytest.mark.parametrize("raw", [
    '{"notes":[{"text":"first"}],"notes":[]}',
    '{"notes":[{"text":"first","text":"second"}]}',
    '{"notes":[{"text":"new","metadata":{"value":NaN}}]}',
    '{"notes":[{"text":"new","metadata":{"value":1e999}}]}',
])
def test_ambiguous_import_preserves_committed_store(store, tmp_path, merge, raw):
    source = tmp_path / "source.json"
    source.write_text(raw)
    before = Path(store.memory_file).read_bytes()
    snapshot = store.data
    assert not store.import_from_json(str(source), merge=merge)
    assert store.data is snapshot and Path(store.memory_file).read_bytes() == before


def test_import_accepts_utf8_bom(store, tmp_path):
    source = tmp_path / "notes.json"
    source.write_text('{"notes":[{"text":"Käse"}]}', encoding="utf-8-sig")
    assert store.import_from_json(str(source))
    assert [row["text"] for row in store.get_all_notes()] == ["existing", "Käse"]


def test_import_replaced_after_read_never_commits(store, tmp_path, monkeypatch):
    source = tmp_path / "notes.json"
    source.write_text('{"notes":[]}')
    read = export.read_private_json

    def replace(*args, **kwargs):
        result = read(*args, **kwargs)
        source.unlink()
        return result

    monkeypatch.setattr(export, "read_private_json", replace)
    assert not store.import_from_json(str(source), merge=False)
    assert store.get_all_notes()[0]["text"] == "existing"


def test_repair_completed_before_lock_is_adopted(tmp_path, monkeypatch):
    path = tmp_path / "memory.json"
    path.write_text("{bad")
    read = persistence.read_private_json

    def repaired(*args, **kwargs):
        monkeypatch.setattr(persistence, "read_private_json", read)
        path.write_text('{"notes":[{"text":"repaired"}]}')
        raise ValueError

    monkeypatch.setattr(persistence, "read_private_json", repaired)
    assert MemoryStore(str(path)).get_all_notes() == [{"text": "repaired"}]
    assert not list(tmp_path.glob("*.corrupt*"))


def test_replacement_during_recovery_never_moves_new_file(tmp_path, monkeypatch):
    path = tmp_path / "memory.json"
    path.write_text("{bad")
    attempts = 0

    def fail(*args, **kwargs):
        nonlocal attempts
        attempts += 1
        if attempts == 2:
            path.write_text('{"notes":[]}')
        raise ValueError

    monkeypatch.setattr(persistence, "read_private_json", fail)
    with pytest.raises(RevisionConflict):
        MemoryStore(str(path))
    assert path.read_text() == '{"notes":[]}'
    assert not list(tmp_path.glob("*.corrupt*"))


def test_failed_initial_write_is_reported(tmp_path, monkeypatch):
    path = tmp_path / "new" / "memory.json"
    monkeypatch.setattr(persistence, "write_private_json", Mock(side_effect=PermissionError))
    with pytest.raises(OSError, match="initialize"):
        MemoryStore(str(path))
    assert not path.exists()


def test_healthy_store_opens_without_acquiring_write_lock(store, monkeypatch):
    monkeypatch.setattr(FileLock, "acquire", Mock(side_effect=AssertionError))
    assert MemoryStore(store.memory_file).data == store.data


def test_busy_writer_does_not_publish_candidate(store):
    store._commit_lock.timeout = 0
    before = store.data
    with FileLock(f"{store.memory_file}.commit.lock"):
        assert not store.add_note("blocked")
    assert store.data is before
    assert store.add_note("later")
    assert [row["text"] for row in store.get_all_notes()] == ["existing", "later"]


def test_replacement_during_refresh_keeps_previous_snapshot(store, monkeypatch):
    path = Path(store.memory_file)
    before = store.data
    path.write_text('{"notes":[]}')
    read = persistence.read_private_json

    def replace(*args, **kwargs):
        result = read(*args, **kwargs)
        path.unlink()
        return result

    monkeypatch.setattr(persistence, "read_private_json", replace)
    with pytest.raises(RevisionConflict):
        store.refresh_if_changed()
    assert store.data is before


def test_symlink_cannot_redirect_recovery_or_updates(store, tmp_path):
    path = Path(store.memory_file)
    original = tmp_path / "original.json"
    path.rename(original)
    path.symlink_to(original)
    before = original.read_bytes()
    with pytest.raises(OSError):
        MemoryStore(str(path))
    assert not store.clear_all()
    assert path.is_symlink() and original.read_bytes() == before


@pytest.mark.parametrize("raw", ['{"notes":[],"notes":[]}', '{"notes":[],"score":Infinity}'])
def test_unreadable_store_preserved_verbatim(tmp_path, raw):
    path = tmp_path / "memory.json"
    path.write_text(raw)
    assert not MemoryStore(str(path)).get_all_notes()
    assert (tmp_path / "memory.json.corrupt").read_text() == raw


def test_child_process_cannot_commit_while_parent_writes(store, monkeypatch):
    write = store._write_data
    script = """
import sys
from filelock import FileLock, Timeout
try:
    with FileLock(sys.argv[1] + '.commit.lock', timeout=0):
        sys.exit(1)
except Timeout:
    pass
"""

    def check_locked(path, data):
        subprocess.run([sys.executable, "-c", script, str(path)], timeout=10, check=True)
        return write(path, data)

    monkeypatch.setattr(store, "_write_data", check_locked)
    assert store.add_note("second")
    assert json.loads(Path(store.memory_file).read_text()) == store.data


@pytest.mark.parametrize("suffix", [".lock", ".commit.lock"])
def test_exports_cannot_replace_live_locks(store, suffix):
    path = Path(f"{store.memory_file}{suffix}")
    with FileLock(path):
        before = path.stat()
        assert not store.export_to_json(str(path))
        assert path.stat().st_ino == before.st_ino
