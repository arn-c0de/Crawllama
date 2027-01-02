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


def test_audit_masks_client_addresses_in_new_and_legacy_events(tmp_path):
    audit = AuditLogger(tmp_path)
    address = "2001:db8::23"
    try:
        audit.log_api_request(address, "/query", "POST", 200, 0.1, ip_address=address)
        assert address not in audit.log_path.read_text()
        audit.log_path.with_suffix(".json.1").write_text(json.dumps({
            "user_id": address, "ip_address": address, "metadata": {"client_ip": address},
        }))
        events = audit.search_logs()
        assert len(events) == 2
        assert address not in json.dumps(events)
        assert audit.search_logs(user_id=address) == []
    finally:
        audit.handler.close()


def test_latest_event_reads_only_one_block(tmp_path, monkeypatch):
    from io import BytesIO

    import core.audit_logger

    audit = AuditLogger(tmp_path)
    try:
        log_data = (b'{"id": 0}\n' * 20000) + b'{"id": 1}\n'
        reads = []

        class RecordingStream(BytesIO):
            def read(self, size=-1):
                reads.append(size)
                return super().read(size)

        monkeypatch.setattr(core.audit_logger, "open", lambda *args, **kwargs: RecordingStream(log_data), raising=False)
        assert audit.search_logs(limit=1) == [{"id": 1}]
        assert len(reads) == 1
        assert 0 < reads[0] < len(log_data)
    finally:
        audit.handler.close()


def _count_parsed_lines(monkeypatch) -> list[bytes]:
    parsed = []
    parse = AuditLogger._parse_event

    def counting(line):
        parsed.append(line)
        return parse(line)

    monkeypatch.setattr(AuditLogger, "_parse_event", staticmethod(counting))
    return parsed


def test_audit_stats_parse_rotated_files_once(tmp_path, monkeypatch):
    audit = AuditLogger(tmp_path, backup_count=2)
    try:
        audit.log_security_event("a", "u", "success")
        audit.handler.doRollover()
        audit.log_authentication("u", "success")
        audit.handler.doRollover()
        audit.log_authentication("u", "failure")
        parsed = _count_parsed_lines(monkeypatch)
        first = audit.get_stats()
        assert len(parsed) == 3
        assert first["total_events"] == 3
        assert first["event_types"] == {"authentication": 2, "security": 1}
        assert list(first["event_types"]) == ["authentication", "security"]  # newest file first
        assert first["file_size_bytes"] == sum(path.stat().st_size for path in tmp_path.iterdir())

        parsed.clear()
        assert audit.get_stats() == first
        assert len(parsed) == 1  # only the live file
        first["event_types"]["authentication"] = 99  # the result is the caller's
        assert audit.get_stats()["event_types"]["authentication"] == 2

        # A rollover renames .1 to .2: still cached. The former live file is new.
        audit.handler.doRollover()
        audit.log_data_access("u", "read", "doc", "success")
        parsed.clear()
        after = audit.get_stats()
        assert len(parsed) == 2
        assert after["event_types"] == {"data_access": 1, "authentication": 2}
        assert after["total_events"] == 3  # the oldest file was dropped by the rollover
        assert len(audit._rotated_counts) == 2
    finally:
        audit.handler.close()


def test_audit_stats_reread_a_replaced_or_removed_rotated_file(tmp_path, monkeypatch):
    audit = AuditLogger(tmp_path)
    rotated = audit.log_path.with_suffix(".json.1")
    try:
        rotated.write_text(json.dumps({"event_type": "old"}) + "\n")
        assert audit.get_stats()["event_types"] == {"old": 1}
        replacement = tmp_path / "replacement"
        replacement.write_text(json.dumps({"event_type": "new"}) + "\n" + json.dumps({"event_type": "new"}) + "\n")
        replacement.replace(rotated)
        assert audit.get_stats()["event_types"] == {"new": 2}
        rotated.unlink()
        assert audit.get_stats()["event_types"] == {}
        assert audit._rotated_counts == {}
    finally:
        audit.handler.close()
