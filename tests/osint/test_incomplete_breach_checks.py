"""Reports and stored results when only some breach sources answered."""
import sqlite3
from contextlib import closing

import pytest

from core.agent.intel_flow import MemoryIntelFlow
from core.agent.osint_email_flow import EmailOSINTMixin
from core.agent.osint_flow import OSINTFlow
from core.memory.store import MemoryStore
from core.osint.compliance import OSINTCompliance
from core.osint.email_intel import EmailIntelligence
from core.osint.email_vuln import EmailVulnerabilityIntel
from core.osint.query_parser import OSINTQueryParser

EMAIL = "a@x.example"


def _reply(breaches=(), failed=()):
    return {"breaches": list(breaches), "sources_queried": ["hibp", "leakcheck"], "sources_failed": list(failed)}


HIT = _reply([{"Name": "Adobe", "Source": "HIBP"}])
CLEAN = _reply()
PARTIAL = _reply(failed=["hibp"])


@pytest.fixture(autouse=True)
def _no_local_lists(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)


def _check(reply):
    return (
        EmailIntelligence().check_data_breaches(EMAIL, reply),
        EmailVulnerabilityIntel().check_vulnerability(EMAIL, reply),
    )


def _report(reply):
    breach, vuln = _check(reply)
    flow, lines = EmailOSINTMixin(), []
    flow._append_breach_section(lines, breach)
    flow._append_vulnerability_section(lines, vuln)
    flow._append_email_summary(lines, 0, breach, vuln)
    return "\n".join(lines)


def test_partial_check_is_not_reported_as_clean():
    report = _report(PARTIAL)
    assert "CLEAN" not in report and "good privacy" not in report
    assert "did not answer: hibp" in report
    assert "✅ CLEAN" in _report(CLEAN)


def test_partial_check_keeps_an_earlier_hit(tmp_path):
    store = MemoryStore(str(tmp_path / "memory.json"))
    store.remember_email(EMAIL)

    def status(reply):
        store.update_email_breach_info(EMAIL, *_check(reply))
        return store.get_email_with_breach_info(EMAIL)["breach_summary"]["status"]

    assert status(PARTIAL) == "INCOMPLETE"
    assert "some breach sources did not answer" in store.format_email_breach_report(EMAIL)
    assert "incomplete" in MemoryIntelFlow._format_email_entry(store.data["emails"][0])
    assert status(HIT) == "COMPROMISED"
    assert status(PARTIAL) == "COMPROMISED"
    assert status(CLEAN) == "SAFE"


def test_every_listed_target_is_analyzed_and_counted():
    parsed = OSINTQueryParser().parse("email:a@x.example, b@y.example, a@x.example")
    assert OSINTFlow._targets(parsed, "email") == ["a@x.example", "b@y.example"]
    assert OSINTFlow._osint_query_types(parsed) == ["email_search", "email_search"]
    parsed = OSINTQueryParser().parse("phone:030 90120000, 040 5550100")
    assert OSINTFlow._targets(parsed, "phone") == ["030 90120000", "040 5550100"]
    parsed = OSINTQueryParser().parse("ip:192.0.2.1")
    assert OSINTFlow._targets(parsed, "ip") == ["192.0.2.1"]


def test_each_target_uses_a_quota_slot(tmp_path):
    compliance = OSINTCompliance.__new__(OSINTCompliance)
    compliance.rate_db = tmp_path / "rate.db"
    compliance.rate_limits = {"email_search": 3}
    with closing(sqlite3.connect(compliance.rate_db)) as db, db:
        db.execute("CREATE TABLE requests (user_id TEXT, query_type TEXT, requested_at REAL)")
    assert compliance._reserve_requests("u", ["email_search"] * 2) is None
    assert compliance._reserve_requests("u", ["email_search"] * 2) == "email_search"  # nothing reserved
    assert compliance._reserve_requests("u", ["email_search"]) is None
    assert compliance._reserve_requests("u", ["email_search"]) == "email_search"
