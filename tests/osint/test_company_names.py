"""Company names in quotes and questions, and searches without an answer."""
from types import SimpleNamespace

import pytest

from core.osint import company_intel
from core.osint.company_intel import CompanyIntelligence


@pytest.mark.parametrize(("query", "name"), [
    ('company:"Acme GmbH"', "Acme GmbH"),
    ('company:"Acme GmbH" country:de', "Acme GmbH"),
    ("company:'Acme GmbH'", "Acme GmbH"),
    ("company:„Acme GmbH“", "Acme GmbH"),
    ('"Acme GmbH"', "Acme GmbH"),
    ('Was macht die Firma "Acme"?', "Acme"),
    ('Siemens AG "Vorstand"', "Siemens AG"),
    ("Was macht die Siemens AG?", "Siemens AG"),
    ("Wer sitzt im Vorstand der Siemens AG?", "Siemens AG"),
    ("Who is the CEO of Deutsche Bank AG?", "Deutsche Bank AG"),
    ("who owns siemens ag", "siemens ag"),
    ("Wem gehört die Müller und Söhne GmbH & Co. KG?", "Müller und Söhne GmbH & Co. KG"),
    ("Firma kaufland Vertrieb GmbH", "kaufland Vertrieb GmbH"),
    ("Risk Management Solutions GmbH", "Risk Management Solutions GmbH"),
    ("Firma Bosch?", "Bosch"),
    ("Wer ist im Vorstand der Firma Bosch?", "Bosch"),
    ("who is on the board of the company Tesla", "Tesla"),
    ("Allianz Asset Management GmbH", "Allianz Asset Management GmbH"),
    ("company info about Apple", "Apple"),
    ("Unternehmen McDonald's", "McDonald's"),
    ("analyse company examplecorp systems", "examplecorp systems"),
    ('""', ""),
])
def test_company_name(query, name):
    assert CompanyIntelligence.extract_company_name(query) == name


def _report(monkeypatch, search):
    monkeypatch.setattr(company_intel, "search_with_fallback", search)
    intel = CompanyIntelligence({})
    intel.domain_intelligence = SimpleNamespace(analyze_domain=lambda domain: {})
    return intel.format_report(intel.analyze_company('company:"Acme GmbH"'))


def test_search_without_results_is_no_all_clear(monkeypatch):
    report = _report(monkeypatch, lambda query, **options: [])
    assert "No strong risk signals" not in report
    assert report.count("Not assessed") == 4


def test_answered_search_without_risks_is_reported_as_such(monkeypatch):
    hit = {"title": "Acme GmbH", "url": "https://acme.example/", "snippet": "Acme GmbH products"}
    report = _report(monkeypatch, lambda query, **options: [hit])
    assert "No strong risk signals found." in report
    assert "Not assessed" not in report
    assert f"   {hit['url']}" in report.splitlines()
