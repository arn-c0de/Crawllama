"""Publication, retention and streaming checks for local arena artifacts."""
import json
import os
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import Barrier, Event

import pytest

from arena import store as storage
from arena.eval import BaselineRegistry
from arena.history import HistoryStore
from arena.retention import delete_run, purge_all, rebuild_index
from arena.schema import RunSummary
from arena.store import ArenaStore, iter_jsonl, write_secure
from tests.arena.test_store import _make_run


@pytest.mark.parametrize("part", ["summary", "result", "count"])
def test_inconsistent_run_refused_before_publish(tmp_path, part):
    store = ArenaStore(tmp_path)
    manifest, results, summary = _make_run("trial")
    if part == "count":
        summary.scenario_count += 1
    elif part == "result":
        results[0].run_id = "other"
    else:
        summary.run_id = "other"
    with pytest.raises(ValueError):
        store.write_run(manifest, results, summary)
    assert not store.list_runs()
    assert not store.find_incomplete()
    assert not store.index_path.exists()


def test_existing_partial_is_never_reused_or_removed(tmp_path):
    store = ArenaStore(tmp_path)
    previous = store.runs_dir / "trial.partial"
    previous.mkdir(parents=True)
    (previous / "original").write_text("unrelated")
    store.write_run(*_make_run("trial"))
    assert (previous / "original").read_text() == "unrelated"
    assert store.list_runs() == ["trial"]


def test_duplicate_writers_publish_exactly_once(tmp_path):
    start = Barrier(4)

    def publish(i):
        manifest, results, summary = _make_run("shared")
        results[0].raw_output = str(i)
        start.wait(3)
        try:
            ArenaStore(tmp_path).write_run(manifest, results, summary)
        except FileExistsError:
            return None
        return str(i)

    with ThreadPoolExecutor(max_workers=4) as pool:
        winners = [winner for winner in pool.map(publish, range(4)) if winner is not None]
    store = ArenaStore(tmp_path)
    assert winners == [store.read_results("shared")[0].raw_output]
    assert [row.run_id for row in store.iter_index()] == ["shared"]
    assert store.find_incomplete() == []


def test_failed_serialization_removes_only_own_work(tmp_path, monkeypatch):
    store = ArenaStore(tmp_path)
    old = store.write_run(*_make_run("old"))
    before = store.index_path.read_bytes()
    write = storage.write_secure

    def fail(path, *args, **kwargs):
        if path.name == "summary.json":
            raise OSError("disk full")
        return write(path, *args, **kwargs)

    monkeypatch.setattr(storage, "write_secure", fail)
    with pytest.raises(OSError):
        store.write_run(*_make_run("new"))
    assert list(store.runs_dir.iterdir()) == [old]
    assert store.index_path.read_bytes() == before


def test_rebuild_and_publication_keep_both_runs(tmp_path, monkeypatch):
    store = ArenaStore(tmp_path)
    store.write_run(*_make_run("old"))
    entered, release = Event(), Event()
    read = store.read_summary

    def delayed(name):
        entered.set()
        assert release.wait(5)
        return read(name)

    monkeypatch.setattr(store, "read_summary", delayed)
    with ThreadPoolExecutor(max_workers=2) as pool:
        rebuilding = pool.submit(rebuild_index, store)
        try:
            assert entered.wait(2)
            publishing = pool.submit(ArenaStore(tmp_path).write_run, *_make_run("new"))
            with pytest.raises(TimeoutError):
                publishing.result(timeout=0.1)
        finally:
            release.set()
        rebuilding.result()
        publishing.result()
    assert sorted(row.run_id for row in store.iter_index()) == ["new", "old"]


def test_readers_ignore_staging_and_unmarked_directories(tmp_path):
    store = ArenaStore(tmp_path)
    folder = store.write_run(*_make_run("a"))
    folder.rename(store.runs_dir / "a.partial")
    assert not store.list_runs()
    assert not store.is_complete("a.partial")
    for reader in (store.read_summary, store.read_manifest, store.read_results):
        with pytest.raises(ValueError):
            reader("a.partial")


def test_replacement_is_atomic_and_restores_private_mode(tmp_path, monkeypatch):
    path = tmp_path / "output"
    path.write_text("before")
    path.chmod(0o644)
    sync = os.fsync

    def fail(fd):
        raise OSError("disk full")

    monkeypatch.setattr(os, "fsync", fail)
    with pytest.raises(OSError):
        write_secure(path, "incomplete")
    assert path.read_text() == "before"
    assert list(tmp_path.iterdir()) == [path]
    monkeypatch.setattr(os, "fsync", sync)
    write_secure(path, "after")
    assert path.read_text() == "after"
    if os.name == "posix":
        assert path.stat().st_mode & 0o777 == 0o600


def test_jsonl_stream_handles_unicode_line_separators(tmp_path, monkeypatch):
    path = tmp_path / "rows.jsonl"
    summary = _make_run("a")[2]
    summary.model = "line\u2028separator"
    path.write_text(summary.model_dump_json() + "\n\ninvalid\n")

    def forbid(*args, **kwargs):
        raise AssertionError("whole-file read")

    monkeypatch.setattr(Path, "read_text", forbid)
    rows = iter_jsonl(path, RunSummary)
    assert next(rows) == summary
    with pytest.raises(ValueError, match="3"):
        next(rows)


def test_concurrent_baseline_promotions_keep_other_profiles(tmp_path):
    store = ArenaStore(tmp_path)
    store.write_run(*_make_run("shared"))
    barrier = Barrier(6)

    def promote(i):
        barrier.wait(3)
        BaselineRegistry(ArenaStore(tmp_path)).set("suite", str(i), "shared")

    with ThreadPoolExecutor(max_workers=6) as pool:
        list(pool.map(promote, range(6)))
    assert BaselineRegistry(store).all()["suite"] == {str(i): "shared" for i in range(6)}


@pytest.mark.parametrize("operation", ["delete", "purge"])
def test_retention_never_follows_nested_directory_links(tmp_path, operation):
    store = ArenaStore(tmp_path / "arena")
    run = store.write_run(*_make_run("a"))
    other = tmp_path / "outside"
    other.mkdir()
    original = other / "value"
    original.write_text("keep")
    try:
        (run / "linked").symlink_to(other, target_is_directory=True)
    except OSError:
        pytest.skip("directory links unavailable")
    if operation == "purge":
        purge_all(store)
    else:
        delete_run(store, "a")
    assert original.read_text() == "keep"


@pytest.mark.parametrize("target, date", [
    ("", "2026-01-01"), ("..", "2026-01-01"), ("target", "2026-02-29"),
    ("target", "20260203"), ("target", "2026-01-01/extra"),
])
def test_snapshot_identity_is_validated(tmp_path, target, date):
    with pytest.raises(ValueError):
        HistoryStore(tmp_path).write_snapshot(target, date, {})


def test_snapshot_payload_cannot_override_identity(tmp_path):
    history = HistoryStore(tmp_path)
    saved = history.write_snapshot("demo", "2026-01-01", {"target": "other", "date": "wrong"})
    assert json.loads(saved.read_text()) == {"target": "demo", "date": "2026-01-01"}


def test_interrupted_index_append_can_be_rebuilt(tmp_path, monkeypatch):
    store = ArenaStore(tmp_path)
    store.write_run(*_make_run("a"))
    before = store.index_path.read_bytes()
    write = storage.write_secure

    def fail_index(path, text, **kwargs):
        if path == store.index_path:
            write(path, text[:4], **kwargs)
            raise OSError("index interrupted")
        write(path, text, **kwargs)

    monkeypatch.setattr(storage, "write_secure", fail_index)
    with pytest.raises(OSError):
        store.write_run(*_make_run("b"))
    assert store.index_path.read_bytes() == before
    assert store.is_complete("b")
    assert rebuild_index(store) == 2
    assert [row.run_id for row in store.iter_index()] == ["a", "b"]


def test_index_iteration_uses_bounded_snapshot_across_new_appends(tmp_path):
    store = ArenaStore(tmp_path)
    store.write_run(*_make_run("first"))
    store.write_run(*_make_run("second"))
    rows = store.iter_index()
    assert next(rows).run_id == "first"
    ArenaStore(tmp_path).write_run(*_make_run("new"))
    assert [row.run_id for row in rows] == ["second"]
    assert [row.run_id for row in store.iter_index()] == ["first", "second", "new"]


def test_snapshot_names_round_trip_without_collisions(tmp_path):
    history = HistoryStore(tmp_path)
    for target in ["a_b", "a b", "a/b"]:
        history.write_snapshot(target, "2026-03-04", {"note": target})
    assert history.targets() == ["a b", "a/b", "a_b"]
    for target in history.targets():
        assert [row["note"] for row in history.timeline(target)] == [target]


def test_snapshot_keeps_legacy_data_separate(tmp_path):
    history = HistoryStore(tmp_path)
    legacy = history.history_dir / "a_b"
    legacy.mkdir(parents=True)
    (legacy / "2026-03-03.json").write_text('{"target":"a b","date":"2026-03-03"}')
    assert history.targets() == ["a b"]
    with pytest.raises(FileExistsError):
        history.write_snapshot("a b", "2026-03-03", {})
    history.write_snapshot("a b", "2026-03-04", {})
    assert [row["date"] for row in history.timeline("a b")] == ["2026-03-03", "2026-03-04"]
    assert history.timeline("a_b") == []
