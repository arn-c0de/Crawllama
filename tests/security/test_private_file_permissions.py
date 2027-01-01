"""Files holding queries, results or OSINT targets must be owner-only."""

import logging
import os
import stat

import pytest

pytestmark = pytest.mark.skipif(os.name == "nt", reason="POSIX file modes")


def _mode(path) -> int:
    return stat.S_IMODE(os.stat(path).st_mode)


@pytest.fixture(autouse=True)
def _permissive_umask():
    old = os.umask(0o022)
    yield
    os.umask(old)


def test_ensure_private_file_tightens_existing_file(tmp_path):
    from utils.private_files import ensure_private_file

    target = tmp_path / "f.json"
    target.write_text("old")
    target.chmod(0o644)
    ensure_private_file(target)
    assert _mode(target) == 0o600
    assert target.read_text() == ""


def test_memory_store_and_exports_are_private(tmp_path):
    from core.memory_store import MemoryStore

    store = MemoryStore(memory_file=str(tmp_path / "memory.json"))
    assert store.remember_email("target@example.com")
    assert _mode(tmp_path / "memory.json") == 0o600

    assert store.export_to_json(str(tmp_path / "export.json"))
    assert _mode(tmp_path / "export.json") == 0o600

    snapshot = store.export_memory_snapshot(str(tmp_path / "exports"))
    for exported in (tmp_path / "exports").iterdir():
        assert _mode(exported) == 0o600, (exported, snapshot)


def test_session_file_is_private(tmp_path):
    from core.agent.session import SessionManager

    session = SessionManager(session_file=tmp_path / "session.json")
    assert session.save()
    assert _mode(tmp_path / "session.json") == 0o600


def test_cache_entries_are_private(tmp_path):
    from core.cache import CacheManager

    cache = CacheManager(cache_dir=str(tmp_path / "cache"))
    cache.set("query", {"answer": "x"})
    files = list((tmp_path / "cache").glob("*.json"))
    assert files and all(_mode(f) == 0o600 for f in files)


def test_breach_source_audit_log_is_private(tmp_path, monkeypatch):
    from core.osint.sources import manager

    log_dir = tmp_path / "osint"
    monkeypatch.setattr(manager, "OSINT_LOG_DIR", log_dir)
    breach_manager = manager.BreachManager(config={})
    breach_manager._log_source_query("fixture", "person@example.com", 0, True)

    path, = log_dir.glob("breach_queries_*.jsonl")
    assert _mode(log_dir) == 0o700
    assert _mode(path) == 0o600

    path.chmod(0o644)
    breach_manager._log_source_query("fixture", "person@example.com", 0, False)
    assert _mode(path) == 0o600
    assert len(path.read_text().splitlines()) == 2
    assert "person@example.com" not in path.read_text()


def test_secure_rotating_handler_is_private(tmp_path):
    from utils.logger import SecureRotatingFileHandler

    handler = SecureRotatingFileHandler(tmp_path / "app.log", maxBytes=10, backupCount=1)
    try:
        handler.emit(logging.makeLogRecord({"msg": "x" * 50}))
        handler.emit(logging.makeLogRecord({"msg": "y" * 50}))  # forces a rollover
    finally:
        handler.close()
    for log_file in tmp_path.glob("app.log*"):
        assert _mode(log_file) == 0o600


@pytest.mark.parametrize("link", ["symlink", "hardlink"])
def test_log_handler_refuses_linked_files(tmp_path, link):
    from utils.logger import SecureRotatingFileHandler

    unrelated = tmp_path / "unrelated.json"
    unrelated.write_text("unchanged")
    path = tmp_path / "app.log"
    if link == "symlink":
        path.symlink_to(unrelated)
    else:
        os.link(unrelated, path)
    with pytest.raises(OSError):
        SecureRotatingFileHandler(path)
    assert unrelated.read_text() == "unchanged"
    assert _mode(unrelated) == 0o644


def test_audit_search_ignores_linked_archive(tmp_path):
    from core.audit_logger import AuditLogger

    audit = AuditLogger(tmp_path)
    try:
        unrelated = tmp_path / "unrelated.json"
        unrelated.write_text('{"event_type": "unrelated"}\n')
        (tmp_path / "audit.json.1").symlink_to(unrelated)
        assert audit.search_logs() == []
    finally:
        audit.handler.close()


def test_plugin_reader_requires_bounded_regular_source(tmp_path, monkeypatch):
    from core.plugins import verification

    source = tmp_path / "demo.py"
    source.write_bytes(b"# demo\n")
    linked = tmp_path / "linked.py"
    linked.symlink_to(source)
    with pytest.raises(OSError):
        verification.plugin_sha256(linked)
    monkeypatch.setattr(verification, "_MAX_PLUGIN_SOURCE_BYTES", 4)
    with pytest.raises(verification.PluginVerificationError, match="exceeds"):
        verification.plugin_sha256(source)


def test_private_writer_publishes_only_complete_files(tmp_path):
    from utils.private_files import private_file_writer

    path = tmp_path / "session.json"
    with private_file_writer(path) as first:
        first.write("first")
        with private_file_writer(path) as second:
            second.write("second")
        assert path.read_text() == "second"
    assert path.read_text() == "first"

    with pytest.raises(ValueError):
        with private_file_writer(path) as interrupted:
            interrupted.write("partial")
            raise ValueError("aborted")
    assert path.read_text() == "first"
    assert list(tmp_path.iterdir()) == [path]


def test_cli_saves_config_privately(tmp_path):
    import json

    from cli.bootstrap import save_config

    config_path = tmp_path / "config.json"
    assert save_config({"example": "setting"}, str(config_path))
    assert _mode(config_path) == 0o600
    assert json.loads(config_path.read_text()) == {"example": "setting"}
