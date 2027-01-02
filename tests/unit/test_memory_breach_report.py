"""Stored breach results of an email: what is kept, the status shown and the report text."""
import pytest

from core.memory.breach import MAX_STORED_BREACH_SOURCES, MAX_STORED_BREACHES, breach_date, breach_name
from core.memory.store import MemoryStore

EMAIL = "jane@corp.example"


@pytest.fixture
def store(tmp_path):
    memory = MemoryStore(str(tmp_path / "memory.json"))
    memory.remember_email(EMAIL)
    return memory


def _pwned(count=2, **extra):
    breaches = [{"Name": f"Breach{i}", "BreachDate": f"201{i}-01-01"} for i in range(count)]
    return {"pwned": True, "breach_count": count, "paste_count": 1, "severity": "high",
            "last_breach": "2019-05-01", "breaches": breaches, **extra}


def _leaked(count=1):
    sources = [{"source": f"combo{i}.txt", "type": "public_list"} for i in range(count)]
    return {"vulnerable": True, "leak_count": count, "severity": "medium",
            "found_in": [s["source"] for s in sources], "breach_sources": sources}


def test_breach_result_for_an_unknown_email_is_not_stored(store):
    assert store.update_email_breach_info("nobody@corp.example", _pwned()) is False
    assert [e["value"] for e in store.get_all_emails()] == [EMAIL]
    assert store.get_email_with_breach_info("nobody@corp.example") is None
    assert store.format_email_breach_report("nobody@corp.example") == "Email nobody@corp.example not found in memory."


def test_email_lookup_ignores_case_and_surrounding_spaces(store):
    assert store.update_email_breach_info(f"  {EMAIL.upper()} ", _pwned()) is True
    assert store.get_email_with_breach_info(EMAIL.title())["breach_summary"]["status"] == "COMPROMISED"


def test_never_scanned_email_has_no_verdict(store):
    assert store.get_email_with_breach_info(EMAIL)["breach_summary"] is None
    report = store.format_email_breach_report(EMAIL)
    assert "Status: NO SCAN DATA" in report and "SAFE" not in report


def test_compromised_report_lists_breaches_and_leaks(store):
    store.update_email_breach_info(EMAIL, _pwned(), _leaked())
    info = store.get_email_with_breach_info(EMAIL)
    assert info["breach_summary"]["status"] == "COMPROMISED"  # a breach outranks a leak
    assert [d["type"] for d in info["breach_summary"]["details"]] == ["Data Breach", "Public Leak"]

    report = store.format_email_breach_report(EMAIL)
    assert "🚨 Status: COMPROMISED" in report
    assert "Data Breach - Severity: HIGH" in report and "Breach Count: 2" in report and "Paste Count: 1" in report
    assert "Last Breach: 2019-05-01" in report
    assert "  1. Breach0 (2010-01-01)\n  2. Breach1 (2011-01-01)" in report
    assert "Public Leak - Severity: MEDIUM" in report and "Found in: combo0.txt" in report
    assert "  1. combo0.txt (public_list)" in report


def test_leak_without_breach_is_exposed_not_safe(store):
    store.update_email_breach_info(EMAIL, {"pwned": False}, _leaked())
    assert store.get_email_with_breach_info(EMAIL)["breach_summary"]["status"] == "EXPOSED"
    report = store.format_email_breach_report(EMAIL)
    assert "🔓 Status: EXPOSED" in report and "Data Breach" not in report


def test_clean_result_is_safe_with_a_check_date(store):
    store.update_email_breach_info(EMAIL, {"pwned": False}, {"vulnerable": False})
    summary = store.get_email_with_breach_info(EMAIL)["breach_summary"]
    assert summary["status"] == "SAFE" and summary["details"] == [] and summary["last_checked"]
    assert "✅ Status: SAFE" in store.format_email_breach_report(EMAIL)


def test_check_without_any_answer_is_unknown_and_not_dated(store):
    store.update_email_breach_info(EMAIL, {"pwned": False, "inconclusive": True}, {"vulnerable": False, "inconclusive": True})
    summary = store.get_email_with_breach_info(EMAIL)["breach_summary"]
    assert summary["status"] == "UNKNOWN" and summary["last_checked"] is None
    report = store.format_email_breach_report(EMAIL)
    assert "Status: UNKNOWN (no breach source answered)" in report and "Last Checked: Never" in report


def test_unanswered_check_keeps_an_earlier_result_and_its_date(store):
    store.update_email_breach_info(EMAIL, _pwned(), _leaked())
    before = store.get_email_with_breach_info(EMAIL)["breach_summary"]
    store.update_email_breach_info(EMAIL, {"pwned": False, "inconclusive": True}, {"vulnerable": False, "inconclusive": True})
    assert store.get_email_with_breach_info(EMAIL)["breach_summary"] == before


def test_stored_breaches_and_leak_sources_are_capped_but_counts_stay_true(store):
    store.update_email_breach_info(EMAIL, _pwned(count=9), _leaked(count=14))
    details = store.get_email_with_breach_info(EMAIL)["breach_summary"]["details"]
    assert len(details[0]["breaches"]) == MAX_STORED_BREACHES and details[0]["breach_count"] == 9
    assert len(details[1]["sources"]) == MAX_STORED_BREACH_SOURCES and details[1]["leak_count"] == 14


def test_report_tolerates_plain_names_and_missing_severity(store):
    store.update_email_breach_info(
        EMAIL,
        {"pwned": True, "breach_count": 1, "severity": None, "breaches": ["Adobe"]},
        {"vulnerable": True, "leak_count": 1, "severity": None, "breach_sources": ["combo.txt"]},
    )
    report = store.format_email_breach_report(EMAIL)
    assert "Data Breach - Severity: UNKNOWN" in report and "  1. Adobe\n" in report
    assert "Public Leak - Severity: UNKNOWN" in report and "  1. combo.txt\n" in report
    assert "Last Breach" not in report and "Found in" not in report


def test_returned_breach_info_cannot_change_the_store(store):
    store.update_email_breach_info(EMAIL, _pwned())
    info = store.get_email_with_breach_info(EMAIL)
    info["breach_summary"]["details"][0]["breaches"].clear()
    info["metadata"]["breach_data"]["hibp"]["pwned"] = False
    assert store.get_email_with_breach_info(EMAIL)["breach_summary"]["status"] == "COMPROMISED"
    assert len(store.get_email_with_breach_info(EMAIL)["breach_summary"]["details"][0]["breaches"]) == 2


def test_breach_results_survive_a_reload(store):
    store.update_email_breach_info(EMAIL, _pwned())
    reloaded = MemoryStore(store.memory_file)
    assert reloaded.get_email_with_breach_info(EMAIL)["breach_summary"]["status"] == "COMPROMISED"


@pytest.mark.parametrize("breach,name,date", [
    ({"Name": "Adobe", "BreachDate": "2013-10-04"}, "Adobe", "2013-10-04"),
    ({"name": "local list", "date": "2020"}, "local list", "2020"),
    ({"Title": "LinkedIn Scrape", "Date": "2021-06"}, "LinkedIn Scrape", "2021-06"),
    ({"Name": "", "BreachDate": None}, "Unknown", "Unknown"),
])
def test_breach_name_and_date_of_every_source_format(breach, name, date):
    assert (breach_name(breach), breach_date(breach)) == (name, date)
