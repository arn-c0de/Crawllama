"""Audit log isolation, redaction and bounded result retrieval."""
import json

from core.audit_logger import AuditLogger


def test_audit_writers_are_isolated_and_mask_configuration_values(tmp_path):
    first = AuditLogger(tmp_path / "first")
    second = AuditLogger(tmp_path / "second")
    try:
        first.log_config_change("owner", "provider.api_key", "private-before", "private-after")
        first.log_config_change("owner", "provider", {}, {"password": "private-nested"})
        first.log_authentication("owner", "failure", error="Authorization: Bearer private-token")
        assert "private-" not in first.log_path.read_text()
        assert len(first.search_logs()) == 3
        assert second.search_logs() == []
    finally:
        first.handler.close()
        second.handler.close()


def test_audit_search_handles_block_boundaries_rotation_and_bad_records(tmp_path):
    audit = AuditLogger(tmp_path)
    try:
        large = {"event_type": "ok", "text": "ä" * 80000}
        newest = {"event_type": "ok", "id": 2}
        older = {"event_type": "ok", "id": 0}
        audit.log_path.with_suffix(".json.1").write_text(json.dumps(older))
        audit.log_path.write_bytes(
            json.dumps(large, ensure_ascii=False).encode() + b'\n\xff\n[]\n'
            + json.dumps(newest).encode()
        )
        assert audit.search_logs(limit=0) == []
        assert audit.search_logs(limit=-1) == []
        assert audit.search_logs(limit=2) == [newest, large]
        assert audit.search_logs(event_type="ok") == [newest, large, older]
        assert audit.get_stats()["event_types"] == {"ok": 3}  # including the rotated file
    finally:
        audit.handler.close()


def test_latest_event_reads_only_one_block(tmp_path, monkeypatch):
    from io import BytesIO
    from pathlib import Path

    audit = AuditLogger(tmp_path)
    try:
        log_data = (b'{"id": 0}\n' * 20000) + b'{"id": 1}\n'
        reads = []

        class RecordingStream(BytesIO):
            def read(self, size=-1):
                reads.append(size)
                return super().read(size)

        monkeypatch.setattr(Path, "open", lambda *args: RecordingStream(log_data))
        assert audit.search_logs(limit=1) == [{"id": 1}]
        assert len(reads) == 1
        assert 0 < reads[0] < len(log_data)
    finally:
        audit.handler.close()
