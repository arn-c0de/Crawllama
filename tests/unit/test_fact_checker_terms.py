"""Search terms and page cache of the Wikipedia fact check."""
from threading import Barrier
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from core.hallu import fact_checker
from core.hallu.fact_checker import FactChecker
from utils import wikimedia


def test_terms_keep_umlauts_and_text_order():
    terms = FactChecker({})._extract_key_terms("Künstliche Intelligenz in München, Zürich und 2024_x")
    assert terms == ["intelligenz", "künstliche", "münchen", "zürich", "und"]


@pytest.fixture
def pages(monkeypatch):
    fetched = []

    def page(title, **kwargs):
        fetched.append(title)
        return SimpleNamespace(
            content="Entirely unrelated text. " * 20,
            url="https://example.org", title=title, disambiguation=False,
        )

    monkeypatch.setattr(fact_checker, "wiki_best_match", page)
    return fetched


def test_page_without_match_is_fetched_once(pages):
    claims = ["Quantum 1900 1901 1902 1903", "Quantum 2000 2001 2002 2003"]
    results = FactChecker({}).check_facts(claims)
    assert pages == ["quantum"]
    assert [(r["checked"], r["verified"]) for r in results] == [(True, False), (True, False)]


def test_articles_of_all_terms_are_fetched_together(monkeypatch):
    together = Barrier(4, timeout=5)  # breaks if the lookups run one after another

    def lookup(term, **kwargs):
        together.wait()

    monkeypatch.setattr(fact_checker, "wiki_best_match", lookup)
    claims = ["Quantum physics 1900", "Relativity theory 1905"]
    results = FactChecker({}).check_facts(claims)
    assert [r["claim"] for r in results] == claims
    assert not together.broken and not any(r["checked"] for r in results)


def test_second_term_can_confirm_a_claim(monkeypatch):
    claim = "Photosynthesis converts sunlight"
    monkeypatch.setattr(fact_checker, "wiki_best_match", lambda term, **kwargs: SimpleNamespace(
        content=claim if term == "sunlight" else "0" * 300, url=f"https://example.org/{term}", title=term,
        disambiguation=False))
    monkeypatch.setattr(FactChecker, "_extract_key_terms", lambda self, text: ["photosynthesis", "sunlight"])
    result = FactChecker({}).check_facts([claim])[0]
    assert result["verified"] and [s["title"] for s in result["sources"]] == ["sunlight"]


@pytest.mark.parametrize(("body", "title"), [
    ({"query": {"pages": [{"title": "Eiffel Tower", "extract": "A tower."}]}}, "Eiffel Tower"),
    ({"batchcomplete": True}, None),  # MediaWiki leaves out "query" when nothing was found
])
def test_best_match_needs_one_request(monkeypatch, body, title):
    response = Mock(status_code=200)
    response.json.return_value = body
    request = Mock(return_value=response)
    monkeypatch.setattr(wikimedia, "request_provider", request)
    page = wikimedia.wiki_best_match("eiffel tower")
    assert (page and page.title) == title
    request.assert_called_once()
