"""Search terms and page cache of the Wikipedia fact check."""
import time
from threading import Barrier, Event
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from core.hallu import fact_checker
from core.hallu.fact_checker import FactChecker
from utils import wikimedia


def test_terms_keep_umlauts_and_text_order():
    terms = FactChecker({})._extract_key_terms("Künstliche Intelligenz in München, Zürich und 2024_x")
    assert terms == ["Künstliche Intelligenz", "München", "Zürich"]
    assert FactChecker({})._extract_key_terms("it was founded in the nineties") == ["nineties", "founded"]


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
    assert pages == ["Quantum"]
    assert [(r["checked"], r["verified"]) for r in results] == [(True, False), (True, False)]


def test_articles_of_all_terms_are_fetched_together(monkeypatch):
    together = Barrier(4, timeout=5)  # breaks if the lookups run one after another

    def lookup(term, **kwargs):
        together.wait()

    monkeypatch.setattr(fact_checker, "wiki_best_match", lookup)
    claims = ["Albert Einstein met Marie Curie", "Isaac Newton met Edmond Halley"]
    results = FactChecker({}).check_facts(claims)
    assert [r["claim"] for r in results] == claims
    assert not together.broken and not any(r["checked"] for r in results)


TOWER = "Der Eiffelturm ist ein 330 Meter hoher Turm in Paris. Er wurde von 1887 bis 1889 erbaut."


@pytest.mark.parametrize(("claim", "title", "checked", "verified"), [
    ("Der Eiffelturm in Paris ist 330 Meter hoch", "Eiffelturm", True, True),
    ("Der Eiffelturm in Paris ist 250 Meter hoch", "Eiffelturm", True, False),
    ("Der Eiffelturm in Paris ist 330 Meter hoch", "Maurice Koechlin", False, False),  # not about the tower
])
def test_german_claims_are_compared_with_the_german_article(monkeypatch, claim, title, checked, verified):
    languages = set()

    def lookup(term, *, lang, **kwargs):
        languages.add(lang)
        return SimpleNamespace(content=TOWER, url="https://example.org", title=title, disambiguation=False)

    monkeypatch.setattr(fact_checker, "wiki_best_match", lookup)
    result = FactChecker({}).check_facts([claim])[0]
    assert (result["checked"], result["verified"]) == (checked, verified)
    assert languages == {"de"}


def test_stalled_lookups_end_together(monkeypatch):
    release = Event()
    monkeypatch.setattr(fact_checker, "wiki_best_match", lambda *args, **kwargs: release.wait(10) and None)
    claims = [f"Albert Einstein met {name} in 1905" for name in ("Curie", "Bohr", "Planck", "Lorentz", "Born")]
    started = time.monotonic()
    try:
        results = FactChecker({"wikipedia_timeout": 0.1}).check_facts(claims)
    finally:
        release.set()
    assert time.monotonic() - started < 3
    assert not any(r["checked"] for r in results)


def test_language_and_numbers_of_a_claim():
    assert fact_checker._language("The tower was built in 1889 and is in Paris") == "en"
    assert fact_checker._language("Albert Einstein wurde 1879 in Ulm geboren") == "de"
    assert fact_checker._numbers("1.000 und 1,000 und 3,5") == {"1000", "3.5"}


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
