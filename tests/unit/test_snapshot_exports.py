"""Exports preserve existing files and publish matching snapshots."""
import json
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from pathlib import Path
from unittest.mock import Mock

import pytest

from core import report_exporter
from core.memory import export
from core.memory.store import MemoryStore


@pytest.fixture
def store(tmp_path, monkeypatch):
    clock = Mock()
    clock.now.return_value = datetime(2026, 12, 29, 12, 0, 0)
    monkeypatch.setattr(export, "datetime", clock)
    memory = MemoryStore(str(tmp_path / "memory.json"))
    assert memory.add_note("initial")
    return memory


def test_concurrent_exports_reserve_distinct_pairs(store, tmp_path):
    directory = tmp_path / "exports"
    with ThreadPoolExecutor(max_workers=4) as pool:
        results = list(pool.map(store.export_memory_snapshot, [str(directory)] * 8))
    assert all(result["success"] for result in results)
    assert len(list(directory.iterdir())) == 16
    for result in results:
        data, text = Path(result["json_file"]), Path(result["txt_file"])
        assert data.stem == text.stem
        assert json.loads(data.read_text()) == store.data
        assert "initial" in text.read_text()


def test_existing_text_alone_is_never_replaced(store, tmp_path):
    existing = tmp_path / "memory_export_20261229_120000.txt"
    existing.write_text("original")
    result = store.export_memory_snapshot(str(tmp_path))
    assert result["success"]
    assert existing.read_text() == "original"
    assert not existing.with_suffix(".json").exists()
    assert Path(result["json_file"]).stem == existing.stem + "-1"


def test_failed_second_file_removes_only_new_export(store, tmp_path, monkeypatch):
    directory = tmp_path / "exports"
    first = store.export_memory_snapshot(str(directory))
    assert first["success"]
    before = {path: path.read_bytes() for path in directory.iterdir()}
    monkeypatch.setattr(store, "_write_snapshot_section", Mock(side_effect=OSError("disk full")))
    assert not store.export_memory_snapshot(str(directory))["success"]
    assert {path: path.read_bytes() for path in directory.iterdir()} == before


def test_snapshot_uses_one_revision_even_if_store_changes(store, tmp_path, monkeypatch):
    write = store._write_data

    def write_and_change(path, *args, **kwargs):
        result = write(path, *args, **kwargs)
        monkeypatch.setattr(store, "_write_data", write)
        assert store.add_note("later")
        return result

    monkeypatch.setattr(store, "_write_data", write_and_change)
    result = store.export_memory_snapshot(str(tmp_path / "exports"))
    assert result["total_entries"] == 1
    assert len(json.loads(Path(result["json_file"]).read_text())["notes"]) == 1
    assert "later" not in Path(result["txt_file"]).read_text()
    assert store.get_summary()["notes"] == 2


def test_report_write_failure_returns_error_without_partial_file(tmp_path, monkeypatch):
    monkeypatch.setattr(report_exporter, "EXPORT_DIR", tmp_path)
    monkeypatch.setattr(report_exporter, "REPORT_KEY_PATH", tmp_path / ".report-key")
    monkeypatch.setattr(report_exporter, "_write_encrypted_report", Mock(side_effect=PermissionError("private path")))
    result = report_exporter.export_report([{"query": "q", "response": "answer"}])
    assert not result["success"] and "private path" not in result["error"]
    assert not list(tmp_path.glob("*.enc"))


def test_parallel_first_reports_share_one_persistent_key(tmp_path, monkeypatch):
    from threading import Barrier

    from utils import secure_config

    destination = tmp_path / "report-same-second.md.enc"
    key = tmp_path / ".report-key"
    monkeypatch.setattr(report_exporter, "_generate_filepath", lambda fmt: destination)
    monkeypatch.setattr(report_exporter, "REPORT_KEY_PATH", key)
    generate = Mock(wraps=secure_config.Fernet.generate_key)
    monkeypatch.setattr(secure_config.Fernet, "generate_key", generate)
    start = Barrier(8, timeout=5)

    def save(index):
        start.wait()
        return report_exporter.export_report([{"query": "q", "response": f"report {index}"}])

    with ThreadPoolExecutor(max_workers=8) as pool:
        results = list(pool.map(save, range(8)))
    assert generate.call_count == 1
    assert len({result["path"] for result in results}) == 8
    for index, result in enumerate(results):
        assert f"report {index}" in report_exporter.decrypt_report(result["path"])


def test_missing_key_during_decryption_does_not_create_new_key(tmp_path, monkeypatch):
    key = tmp_path / ".missing"
    monkeypatch.setattr(report_exporter, "REPORT_KEY_PATH", key)
    path = tmp_path / "report.enc"
    path.write_text("unreadable")
    with pytest.raises(FileNotFoundError):
        report_exporter.decrypt_report(path)
    assert not key.exists()


def test_committed_nested_metadata_is_independent_of_caller(store):
    metadata = {"tags": ["first"]}
    assert store.add_note("new", metadata=metadata)
    metadata["tags"].append("temporary")
    assert store.get_all_notes()[-1]["metadata"]["tags"] == ["first"]
    assert store.data == json.loads(Path(store.memory_file).read_text())
