"""Helpers introduced by the third refactoring round (OSINT)."""
import logging

from core.osint import company_intel
from core.osint.compliance import _DEFAULT_LIMITS, OSINTCompliance
from core.osint.sources.base import BreachResult, BreachSource, guarded_query
from core.osint.sources.local_db_source import first_matching_line
from tools import osint_formatting
from tools.osint_memory_ops import OSINTMemoryOpsMixin, _run_typed_memory_op


class _Response:
    def __init__(self, status_code):
        self.status_code = status_code


class _Source(BreachSource):
    name = "probe"
    rate_limit_delay = 0.25

    def _query(self, email):
        return []

    @guarded_query("Probe query")
    def explode(self):
        raise RuntimeError("boom")


def test_email_hit_defaults():
    hit = BreachResult.email_hit("Dump", source="S", description="d")
    assert hit.to_dict() == {
        "Name": "Dump", "Title": "Dump", "BreachDate": "Unknown", "Description": "d",
        "DataClasses": ["Email addresses"], "IsVerified": False, "IsSensitive": True, "Source": "S",
    }
    other = BreachResult.email_hit("Other", source="S", description="d")
    assert hit.data_classes is not other.data_classes


def test_email_hit_overrides():
    hit = BreachResult.email_hit(
        "n", source="S", description="d", title="t", breach_date="2020",
        is_verified=True, data_classes=["Passwords"], metadata={"line": 3},
    )
    assert (hit.title, hit.breach_date, hit.is_verified) == ("t", "2020", True)
    assert hit.data_classes == ["Passwords"]
    assert hit.to_dict()["Metadata"] == {"line": 3}


def test_request_sleeps_and_filters_status(monkeypatch):
    calls, sleeps = [], []
    monkeypatch.setattr("core.osint.sources.base.request_provider",
                        lambda method, url, **kw: calls.append((method, url, kw)) or _Response(200))
    monkeypatch.setattr("time.sleep", sleeps.append)
    source = _Source()
    assert source._request("get", "https://provider.example", timeout=3).status_code == 200
    assert calls == [("get", "https://provider.example", {"timeout": 3})]
    assert sleeps == [0.25]

    monkeypatch.setattr("core.osint.sources.base.request_provider", lambda *a, **kw: _Response(404))
    assert source._request("post", "https://provider.example", timeout=3) is None
    assert source.last_error is None

    monkeypatch.setattr("core.osint.sources.base.request_provider", lambda *a, **kw: _Response(429))
    assert source._request("post", "https://provider.example", timeout=3) is None
    assert source.last_error == "HTTP 429"


def test_guarded_query_records_and_logs_at_debug(caplog):
    source = _Source()
    with caplog.at_level(logging.DEBUG, logger="crawllama"):
        assert source.explode() == []
    assert source.last_error == "RuntimeError"
    records = [r for r in caplog.records if r.getMessage() == "Probe query failed: RuntimeError"]
    assert [r.levelno for r in records] == [logging.DEBUG]


def test_first_matching_line(tmp_path):
    path = tmp_path / "list.txt"
    path.write_text("a\nneedle 1\nneedle 2\n", encoding="utf-8")
    assert first_matching_line(path, lambda line: "needle" in line) == 2
    assert first_matching_line(path, lambda line: "absent" in line) is None


def test_compliance_limits_from_config(tmp_path):
    defaults = OSINTCompliance(log_dir=str(tmp_path / "a"))
    assert defaults.rate_limits == _DEFAULT_LIMITS == {
        'email_search': 50, 'phone_search': 50, 'general_osint': 100,
    }
    custom = OSINTCompliance(log_dir=str(tmp_path / "b"), config={"osint": {"phone_search_limit": 7}})
    assert custom.rate_limits == {'email_search': 50, 'phone_search': 7, 'general_osint': 100}
    terms = custom.display_terms()
    assert "Email searches: 50/hour" in terms
    assert list(custom.get_usage_stats("u")['remaining_limits']) == list(_DEFAULT_LIMITS)


def test_run_typed_memory_op_outcomes(caplog):
    assert _run_typed_memory_op('forget', 'ip', '1.2.3.4', lambda: (True, "ok")) == {
        'operation': 'forget', 'type': 'ip', 'value': '1.2.3.4', 'success': True, 'message': "ok",
    }
    unknown = _run_typed_memory_op('remember', 'car', 'x', lambda: None)
    assert (unknown['success'], unknown['message']) == (False, "Unknown remember type: car")

    def fail():
        raise ValueError("bad")

    with caplog.at_level(logging.ERROR, logger="crawllama"):
        failed = _run_typed_memory_op('forget', 'ip', 'x', fail)
    assert (failed['success'], failed['message']) == (False, "Error: bad")
    assert "Forget operation failed: bad" in caplog.text


class _Memory:
    def get_summary(self):
        return {"total": 0}

    def __getattr__(self, name):
        if name.startswith("get_all_"):
            return lambda: [name]
        raise AttributeError(name)

    def add_note(self, value):
        return True

    def clear_all(self):
        return True


class _Parsed:
    recall_category = None
    recall_query = None
    remember_type = "NOTE"
    remember_value = "hello"
    forget_type = "all"
    forget_value = None


def test_memory_ops_mixin_handlers():
    tool = OSINTMemoryOpsMixin()
    tool.memory = _Memory()
    recalled = tool._handle_recall(_Parsed())
    assert list(recalled['data']) == ['summary', 'emails', 'phones', 'ips', 'usernames', 'domains', 'notes']
    assert recalled['data']['ips'] == ['get_all_ips']
    assert tool._handle_remember(_Parsed())['message'] == "Note added successfully"
    assert tool._handle_forget(_Parsed()) == {
        'operation': 'forget', 'type': 'all', 'value': None, 'success': True, 'message': "All memory cleared",
    }


def test_batch_sections_keep_layout():
    emails = osint_formatting._format_email_batch_section({
        'analyzed': 2, 'total': 2,
        'summary': {'valid': 1, 'invalid': 0, 'disposable': 0, 'total_variations': 4},
        'results': [
            {'email': 'a@b.de', 'valid': True, 'domain': 'b.de'},
            {'email': 'x', 'error': 'bad'},
        ],
    })
    assert emails == [
        "═══ Batch Email Intelligence ═══",
        "Total Emails Analyzed: 2/2",
        "Summary:",
        "  ✅ Valid: 1",
        "  ❌ Invalid: 0",
        "  🗑️  Disposable: 0",
        "  📊 Total Variations: 4",
        "",
        "Individual Results:",
        "  1. ✅  a@b.de - b.de",
        "  2. ❌ x: bad",
        "",
    ]
    phones = osint_formatting._format_phone_batch_section({
        'analyzed': 1, 'total': 2,
        'summary': {'valid': 1, 'invalid': 0, 'mobile': 1, 'landline': 0, 'countries': ['DE']},
        'results': [
            {'valid': True, 'type': 'mobile', 'country': 'DE', 'formatted': '+49 1'},
            {'input': '123', 'error': 'bad'},
        ],
    })
    assert phones[1] == "Total Phones Analyzed: 1/2"
    assert phones[5:8] == ["  📱 Mobile: 1", "  📞 Landline: 0", "  🌍 Countries: DE"]
    assert phones[-3:] == ["  1. ✅ +49 1 - DE (mobile)", "  2. ❌ 123: bad", ""]


def test_company_regex_constants_and_alnum():
    assert company_intel._alnum("a-b.c_1 Ä") == "abc1"
    assert company_intel.CompanyIntelligence.extract_company_name("Analysiere die Firma ACME country:DE") == "ACME"
