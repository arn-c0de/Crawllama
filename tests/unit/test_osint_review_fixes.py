"""Regressions for misjudged values: phone extraction, limits, handles, redaction."""
import pytest
from rich.console import Console

from cli import context_display
from core.agent.intel_flow import CONTEXT_PHONE_PATTERNS, QUERY_PHONE_PATTERNS, MemoryIntelFlow
from core.osint.compliance import OSINTCompliance
from core.osint.ip_intel import IPIntelligence
from core.osint.phone_intel import PhoneIntelligence
from core.osint.query_enhancer import QueryEnhancer
from tools.osint_tool import OSINTTool
from utils.privacy import redact_phone_number


@pytest.mark.parametrize("text", [
    "IBAN DE89 3704 0044 0532 0130 00",
    "DE89 3704 0044 0532",
    "Bestellung 4711-2024-00815",
    "Bestellnummer: 4711-2024-00815",
    "order no. 4711-2024-00815",
    "Rechnung RE-2024-001234",
    "build 2024.1105.12345",
    "Ticket ID 123-456-7890",
    "AB123 456 7890",
    "SKU#1234-5678-901",
])
@pytest.mark.parametrize("patterns", [CONTEXT_PHONE_PATTERNS, QUERY_PHONE_PATTERNS])
def test_identifiers_are_not_phone_numbers(text, patterns):
    assert MemoryIntelFlow._extract_phones(text, patterns) == []


@pytest.mark.parametrize(("text", "expected"), [
    ("030.123.456.78", ["030.123.456.78"]),
    ("Tel.: 040 822268-0", ["040 822268-0"]),
    ("Kundenservice 030 9012 0000", ["030 9012 0000"]),
    ("meine Nummer 0171 1234567", ["0171 1234567"]),
    ("phone number 555-123-4567", ["555-123-4567"]),
    ("+49 30 90120000, +1 415 555 2671 und +44 20 7946 0958",
     ["+49 30 90120000", "+1 415 555 2671", "+44 20 7946 0958"]),
    ("Bestellung 4711-2024-00815, Rückruf unter (040) 822268-0", ["(040) 822268-0"]),
    ("Fragen zur Rechnung: 030 1234567", ["030 1234567"]),
    ("remember this for reference: +49 30 1234567", ["+49 30 1234567"]),
    ("Order: +1 415 555 2671", ["+1 415 555 2671"]),
    ("Tel030 1234567", ["030 1234567"]),
])
def test_phone_numbers_next_to_other_numbers_are_kept_whole(text, expected):
    assert MemoryIntelFlow._extract_phones(text, QUERY_PHONE_PATTERNS) == expected


def test_other_lookups_follow_the_general_limit(tmp_path):
    compliance = OSINTCompliance(log_dir=str(tmp_path), config={"osint": {"general_osint_limit": 1}})
    compliance.accept_terms("u")
    assert compliance.check_query("jane", "u", "social_search")[0] is True
    assert compliance.check_query("jane", "u", "social_search") == (False, "Rate limit exceeded for social_search")
    # each type still has its own window
    assert compliance.check_query("192.0.2.1", "u", "ip_search")[0] is True
    assert compliance.check_query("192.0.2.1", "u", "ip_search")[0] is False


def test_other_lookups_default_to_the_general_default(tmp_path):
    compliance = OSINTCompliance(log_dir=str(tmp_path))
    assert compliance._limit_for("social_search") == compliance._limit_for("ip_search") == 100
    assert compliance._limit_for("email_search") == 50


@pytest.mark.parametrize(("query", "expected"), [
    ("node.js", False), ("covid-19", False), ("python3", False), ("gpt-4", False), ("e.g.", False),
    ("wi-fi", False), ("mp3", False), ("k8s", False),
    ("john_doe", True), ("jdoe92", True), ("@node.js", True), ("username:node.js", True),
])
def test_words_and_product_names_are_no_usernames(query, expected):
    assert OSINTTool.__new__(OSINTTool)._is_username_query(query) is expected


@pytest.mark.parametrize(("geo", "expected"), [
    ({"latitude": 51.48, "longitude": 0}, "51.48*, 0.00*"),
    ({"latitude": 0.0, "longitude": 32.58}, "0.00*, 32.58*"),
    ({"latitude": "39.0437", "longitude": "-77.4874"}, "39.04*, -77.49*"),
])
def test_coordinates_at_zero_or_as_text_are_reported(geo, expected):
    lines = IPIntelligence._format_geolocation_lines(geo)
    assert f"  Approximate Coordinates: {expected}" in lines


@pytest.mark.parametrize("geo", [
    {"latitude": 51.48}, {"latitude": None, "longitude": None}, {"latitude": "n/a", "longitude": "1"},
])
def test_missing_or_unreadable_coordinates_are_left_out(geo):
    assert not any("Coordinates" in line for line in IPIntelligence._format_geolocation_lines({"city": "X", **geo}))


@pytest.mark.parametrize(("ip", "ip_type"), [("127.0.0.1", "IPv4_Loopback"), ("::1", "IPv6_Loopback")])
def test_loopback_is_not_reported_as_private(ip, ip_type):
    assert IPIntelligence().validate_ip(ip)[:2] == (True, ip_type)


def test_usage_bar_and_available_tokens_stop_at_the_budget(monkeypatch):
    console = Console(record=True, width=120, color_system=None)
    monkeypatch.setattr(context_display, "console", console)
    context_display._print_usage_bar(250.0)
    bar = console.export_text()
    assert bar.count("█") == 50 and "░" not in bar and "250.0%" in bar

    context_display._print_usage_bar(30.0)
    assert console.export_text().count("█") == 15


def test_over_budget_shows_nothing_available(monkeypatch):
    from types import SimpleNamespace

    console = Console(record=True, width=120, color_system=None)
    monkeypatch.setattr(context_display, "console", console)
    monkeypatch.setattr(context_display, "_print_memory_summary", lambda: None)
    agent = SimpleNamespace(
        context_manager=SimpleNamespace(prompt_budget=4, estimate_tokens=lambda text: len(text.split())),
        session=SimpleNamespace(
            conversation_history=[{"query": "a b c d e", "response": "f g h i j"}],
            last_search_results=[], last_search_query="short query", max_history=10,
        ),
    )
    context_display.show_context_status(agent)
    out = console.export_text()
    assert "250.0%" in out and "-" not in out.split("Available")[1].split("Maximum")[0]
    assert "Last Search: 'short query'" in out  # nothing cut, no "..."


@pytest.mark.parametrize(("phone", "expected"), [
    ("+493090120000", "+49-***-***-****"),
    ("+14155552671", "+1-***-***-****"),
    ("+442079460958", "+44-***-***-****"),
    ("+35312345678", "+353-***-***-****"),
    ("+49 30 90120000", "+49-***-***-****"),
    ("+1-555-123-4567", "+1-***-***-****"),
    ("+0301234567", "***-***-****"),
])
def test_phone_redaction_stops_at_the_country_code(phone, expected):
    assert redact_phone_number(phone) == expected


def test_domain_with_surrounding_spaces_needs_no_llm():
    enhancer = QueryEnhancer.__new__(QueryEnhancer)  # no LLM: it must not be asked
    assert enhancer.identify_entity_type(" corp.example ") == "domain"


def test_all_zero_number_gets_no_international_spelling():
    intel = PhoneIntelligence()
    assert intel._normalize_phone("0000000") == "0000000"
    assert intel._normalize_phone("0049 30 90120000") == "+493090120000"
    assert not any(v.startswith("+") for v in intel.generate_variations("0000000"))


@pytest.mark.parametrize(("text", "shown"), [
    ("call back on Monday", "  • call back on Monday"),
    ("n" * 100, "  • " + "n" * 100),
    ("n" * 101, "  • " + "n" * 100 + "..."),
])
def test_only_a_cut_note_ends_with_an_ellipsis(text, shown):
    assert MemoryIntelFlow._format_note_entry({"text": text}) == shown
