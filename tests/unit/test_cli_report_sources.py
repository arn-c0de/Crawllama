"""Exports use citations in the full answer even without numbered session results."""

from types import SimpleNamespace

import pytest

from cli.commands import _cmd_export_report
from core import report_exporter
from core.agent.session import SessionManager


@pytest.mark.parametrize("build", [report_exporter._build_markdown, report_exporter._build_plaintext])
def test_report_redacts_url_credentials_in_the_question_and_answer(build):
    address = "https://account:fixture-secret@example.org/?sig=fixture-signature#contact"
    body = build(address, f"[Reference]({address})", "2027-01-01")
    assert "[Reference](https://example.org/?sig=***REDACTED***#contact)" in body
    assert "fixture-secret" not in body
    assert "fixture-signature" not in body


@pytest.mark.parametrize("fmt", ["md", "txt"])
def test_export_latest_answer_with_inline_sources(monkeypatch, tmp_path, fmt):
    monkeypatch.setattr(report_exporter, "EXPORT_DIR", tmp_path)
    monkeypatch.setattr(report_exporter, "REPORT_KEY_PATH", tmp_path / ".report-key")
    session = SessionManager(tmp_path / "session.json")
    session.record_history("previous", "Outdated [1] https://old.example", context_limit=10)
    citations = "[Source A] [B] [C] [1] [Reference](https://new.example) [blue](https://b.example)"
    session.record_history("current", f"[bold]Summary[/bold]\n{citations}", context_limit=10)
    _cmd_export_report(SimpleNamespace(session=session), f"/export-report {fmt}")
    path, = tmp_path.glob(f"report-*.{fmt}.enc")
    exported = report_exporter.decrypt_report(path)
    assert "current" in exported and citations in exported
    assert "old.example" not in exported
    if fmt == "txt":
        assert "[bold]" not in exported


def test_rich_tags_are_still_removed_around_citations():
    text = "[bold cyan]See [WHO][/bold cyan] [link=https://example.org]here[/link] [#fff000]note[/]"
    assert report_exporter._strip_rich_markup(text) == "See [WHO] here note"


def test_exports_with_identical_timestamp_keep_both_answers(monkeypatch, tmp_path):
    path = tmp_path / "report-20261229-121212.md.enc"
    monkeypatch.setattr(report_exporter, "_generate_filepath", lambda fmt: path)
    monkeypatch.setattr(report_exporter, "REPORT_KEY_PATH", tmp_path / ".report-key")
    first = report_exporter.export_report([{"query": "one", "response": "first answer"}])
    second = report_exporter.export_report([{"query": "two", "response": "second answer"}])
    assert first["path"] != second["path"]
    assert second["path"].endswith("-1.md.enc")
    assert "first answer" in report_exporter.decrypt_report(first["path"])
    assert "second answer" in report_exporter.decrypt_report(second["path"])
