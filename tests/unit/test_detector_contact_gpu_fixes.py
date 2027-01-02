"""Regressions: false contradictions, partial numbers, contact fragments and GPU gaps."""
from types import SimpleNamespace

import pytest

from core.hallu.context_analyzer import ContextAnalyzer
from core.hallu.detector import HallucinationDetector
from core.health import system_monitor
from utils.text_cleaner import get_text_cleaner


@pytest.mark.parametrize(("response", "phrases"), [
    ("Lyon is not the capital and was never a port.", []),
    ("The tower is not open.", ["not open"]),
])
def test_negated_function_words_are_no_contradiction(response, phrases):
    context = "Paris is the capital. The other city is Lyon. The tower is open."
    found = ContextAnalyzer({})._detect_contradictions(response, context)
    assert [item["response_phrase"] for item in found] == phrases


@pytest.mark.parametrize(("response", "context", "unsupported"), [
    ("It grew 5%.", "It grew 15%.", ["5%"]),
    ("It costs $10.", "It costs $100.", ["$10"]),
    ("It costs $10.", "It costs $10.50.", ["$10"]),
    ("Opens 1:30 PM.", "Opens 11:30 PM.", ["1:30 PM"]),
    ("It grew 5% to $10 at 1:30 pm.", "At 1:30 PM it was $10. It grew (5%), then stopped.", []),
])
def test_numbers_must_match_as_a_whole(response, context, unsupported):
    found = HallucinationDetector._find_unsupported_specifics(response, context)
    assert [item["text"] for item in found] == unsupported


def test_contacts_keep_page_order_without_fragments():
    html = "<p>z@x.de a@x.de z@x.de, Tel. +49 30 12345678, office (212) 555-0199, 12.05.2024, +49 30 12345678</p>"
    info = get_text_cleaner().extract_contact_info(html)
    assert info["emails"] == ["z@x.de", "a@x.de"]
    assert [phone.strip() for phone in info["phones"]] == ["+49 30 12345678", "(212) 555-0199"]


@pytest.mark.parametrize(("text", "phones"), [
    ("Tel. 0201/1234567.", ["0201/1234567"]),
    ("Tel. 0201 / 123 45 67, Fax (0201) / 1234568", ["0201 / 123 45 67", "(0201) / 1234568"]),
    ("Tel. +49 (0)201/1234567 12.05.2024", ["+49 (0)201/1234567"]),
    ("Season 2024/2025, due 01/02/2024, page 10/1234567x", ["1234567"]),
    ("<p>https://x.de/0201/12345</p>", []),
])
def test_area_code_before_a_slash_is_kept(text, phones):
    assert [phone.strip() for phone in get_text_cleaner().extract_contact_info(text)["phones"]] == phones


def test_missing_gpu_value_keeps_the_other_values(monkeypatch):
    output = "RTX 4090, 50, 1024, 24576, 60\nMX150, [N/A], 512, 2048, [Not Supported]\n"
    monkeypatch.setattr(system_monitor.subprocess, "run", lambda *_, **__: SimpleNamespace(returncode=0, stdout=output))
    metrics = system_monitor.SystemMonitor()._get_gpu_metrics()
    assert metrics["available"] and metrics["count"] == 2
    assert metrics["utilization"] == [50.0, 0.0]
    assert metrics["temperature"] == [60.0, 0.0]
