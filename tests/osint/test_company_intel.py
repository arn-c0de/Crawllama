import pytest

from core.osint.company_intel import CompanyIntelligence


def test_company_intent_detection():
    assert CompanyIntelligence.is_company_intent("analysiere firma Siemens AG")
    assert CompanyIntelligence.is_company_intent("Siemens AG")
    assert not CompanyIntelligence.is_company_intent("what is photosynthesis")
    assert not CompanyIntelligence.is_company_intent("Who is Angela Merkel")
    assert not CompanyIntelligence.is_company_intent("Explain Newton laws")


def test_extract_company_name():
    name = CompanyIntelligence.extract_company_name(
        "Analysiere die Firma Siemens AG Vorstand und Struktur"
    )
    assert name == "Siemens AG"

    with_hints = CompanyIntelligence.extract_company_name(
        "analyze company Siemens AG country:DE region:de-de lang:de"
    )
    assert with_hints == "Siemens AG"


def test_analyze_company_with_mocked_search(monkeypatch):
    def fake_search(query, **options):
        if "CEO OR CFO" in query:
            return [
                {
                    "title": "Siemens names new CEO",
                    "url": "https://www.siemens.com/press/ceo",
                    "snippet": "CEO Jane Doe will lead Siemens AG from 2026.",
                }
            ]
        if "subsidiaries OR holding" in query:
            return [
                {
                    "title": "Siemens AG – Subsidiaries and holdings",
                    "url": "https://www.siemens.com/investor/structure",
                    "snippet": "The Siemens group includes several subsidiaries and holding entities.",
                }
            ]
        if "lawsuit OR fine" in query:
            return [
                {
                    "title": "Compliance update",
                    "url": "https://www.reuters.com/world/europe/siemens-compliance-update",
                    "snippet": "No major fine reported in the latest compliance update.",
                }
            ]
        return [
            {
                "title": "Siemens AG official website",
                "url": "https://www.siemens.com/",
                "snippet": "Official company profile for Siemens AG.",
            }
        ]

    monkeypatch.setattr("core.osint.company_intel.search_with_fallback", fake_search)

    intel = CompanyIntelligence(config={"search": {"region": "de-de"}, "osint": {"safesearch": "strict"}})
    monkeypatch.setattr(
        intel.domain_intelligence,
        "analyze_domain",
        lambda domain: {"domain": domain, "valid": True, "ips": ["1.1.1.1"]},
    )

    result = intel.analyze_company("Siemens AG")

    assert result["company_name"] == "Siemens AG"
    assert result["official_domain"] == "siemens.com"
    assert result["source_count"] >= 3
    assert result["leadership_signals"]
    assert result["structure_signals"]

    report = intel.format_report(result)
    assert "Company Intelligence" in report
    assert "Likely Official Domain" in report


def test_category_dedup_keeps_specialized_category(monkeypatch):
    def fake_search(query, **options):
        if "CEO OR CFO" in query:
            return [{
                "title": "ExampleCorp appoints CEO",
                "url": "https://example.com/company-update",
                "snippet": "CEO change at ExampleCorp System GmbH & Co. KG.",
            }]
        if "about us products services" in query:
            return [{
                "title": "ExampleCorp profile page",
                "url": "https://example.com/company-update",
                "snippet": "General company profile.",
            }]
        return []

    monkeypatch.setattr("core.osint.company_intel.search_with_fallback", fake_search)

    intel = CompanyIntelligence(config={"search": {"region": "de-de"}, "osint": {"safesearch": "strict"}})
    monkeypatch.setattr(intel.domain_intelligence, "analyze_domain", lambda domain: {})

    result = intel.analyze_company("analyse company examplecorp systems")
    leadership_urls = [s["url"] for s in result["sources_by_category"]["leadership"]]
    profile_urls = [s["url"] for s in result["sources_by_category"]["profile"]]

    assert "https://example.com/company-update" in leadership_urls
    assert "https://example.com/company-update" in profile_urls


def test_risk_category_filters_irrelevant_results(monkeypatch):
    def fake_search(query, **options):
        if "lawsuit OR fine OR sanction OR compliance" in query:
            return [{
                "title": "examplecorp.de - ExampleCorp",
                "url": "https://sur.ly/i/examplecorp.de/",
                "snippet": "Adult content indicators and dangerous content checks.",
            }]
        if "official website company profile" in query:
            return [{
                "title": "ExampleCorp official website",
                "url": "https://www.examplecorp.de/",
                "snippet": "Company profile and products.",
            }]
        return []

    monkeypatch.setattr("core.osint.company_intel.search_with_fallback", fake_search)
    intel = CompanyIntelligence(config={"search": {"region": "de-de"}, "osint": {"safesearch": "strict"}})
    monkeypatch.setattr(intel.domain_intelligence, "analyze_domain", lambda domain: {})

    result = intel.analyze_company("analyse company examplecorp systems")
    assert result["sources_by_category"]["risk"] == []


import pytest as _pytest  # noqa: E402


@_pytest.mark.parametrize("query,name", [
    ("Unternehmensanalyse: Siemens AG", "Siemens AG"),
    ("Firmeninformationen zu SAP SE", "SAP SE"),
    ("Company profile: Tesla", "Tesla"),
    ("Firma Bosch GmbH", "Bosch GmbH"),
])
def test_extract_company_name_compound_labels(query, name):
    from core.osint.company_intel import CompanyIntelligence
    assert CompanyIntelligence.extract_company_name(query) == name


@pytest.mark.parametrize(("name", "domains", "expected"), [
    ("Siemens AG", ["en.wikipedia.org", "press.siemens.com", "siemens.com"], "siemens.com"),
    ("Deutsche Bank", ["bank.de", "deutsche-bank.de"], "deutsche-bank.de"),
    ("Robert Bosch GmbH", ["bosch-stiftung.de", "bosch.com"], "bosch.com"),
    ("Siemens Energy", ["siemens-energy.com", "siemens.com"], "siemens-energy.com"),
    ("Müller GmbH", ["golem.de", "mueller.de"], "mueller.de"),
    ("Acme GmbH", ["acme-tools.com", "gmbh.de"], "acme-tools.com"),
    ("GitHub", ["github.com", "golem.de"], "github.com"),
    ("Kleinfirma GmbH", ["beispielzeitung.de", "golem.de"], ""),
])
def test_official_domain_needs_the_company_name(name, domains, expected):
    assert CompanyIntelligence({})._pick_likely_company_domain(name, domains) == expected


@pytest.mark.parametrize(("category", "text", "relevant"), [
    ("risk", "Acme defines quality and refines processes", False),
    ("risk", "Acme fined by regulator", True),
    ("risk", "Kartellstrafe gegen Acme", True),
    ("leadership", "Acme factory: director of cookies", False),
    ("leadership", "Acme CTO speaks", True),
    ("leadership", "Konzernvorstand von Acme", True),
    ("structure", "Acme withholding tax", False),
    ("structure", "Acme Finanzholding", True),
])
def test_category_terms_ignore_unrelated_words(category, text, relevant):
    assert CompanyIntelligence({})._is_category_relevant(category, text) is relevant
