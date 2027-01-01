"""Search terms and page cache of the Wikipedia fact check."""
from types import SimpleNamespace

import pytest

from core.hallu import fact_checker
from core.hallu.fact_checker import FactChecker


def test_terms_keep_umlauts_and_text_order():
    terms = FactChecker({})._extract_key_terms("Künstliche Intelligenz in München, Zürich und 2024_x")
    assert terms == ["intelligenz", "künstliche", "münchen", "zürich", "und"]


@pytest.fixture
def pages(monkeypatch):
    fetched = []

    def page(title):
        fetched.append(title)
        return SimpleNamespace(content="Entirely unrelated text. " * 20, url="https://example.org", title=title)

    monkeypatch.setattr(fact_checker, "WIKIPEDIA_AVAILABLE", True)
    monkeypatch.setattr(fact_checker, "wikipedia", SimpleNamespace(
        set_rate_limiting=lambda *_, **__: None, search=lambda term, results: [term], page=page,
        exceptions=SimpleNamespace(DisambiguationError=KeyError, PageError=KeyError, WikipediaException=KeyError),
    ))
    return fetched


def test_page_without_match_is_fetched_once(pages):
    claims = ["Quantum 1900 1901 1902 1903", "Quantum 2000 2001 2002 2003"]
    results = FactChecker({}).check_facts(claims)
    assert pages == ["quantum"]
    assert [(r["checked"], r["verified"]) for r in results] == [(True, False), (True, False)]
