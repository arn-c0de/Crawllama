"""List parsing and session routing must agree on numbered sources."""

import pytest

from core.agent.constants import extract_result_numbers, is_result_reference, is_source_list, source_question
from core.agent.intents import SessionRoute, session_route


@pytest.mark.parametrize(("query", "expected"), [
    ("quelle 1 2 3", [1, 2, 3]),
    ("Sources 1, 3, and 5", [1, 3, 5]),
    ("Result 1, result: 3, or result: 4", [1, 3, 4]),
    ("Quelle: 4 bis Quelle: 2", [2, 3, 4]),
    ("results 1-3-5", [1, 2, 3, 4, 5]),
    ("Quellen 1—3, 2 und 5", [1, 2, 3, 5]),
    ("Sources 1-99", [1, 99]),
])
def test_bare_source_lists(query, expected):
    assert is_result_reference(query)
    assert is_source_list(query)
    assert extract_result_numbers(query) == expected


@pytest.mark.parametrize("query", [
    "results 5-10 years ago",
    "Ergebnisse 1,5 Prozent",
    "results 20 to 25%",
    "Ergebnisse 3 bis 5 Tage später",
    "results 3–4.5 months later",
])
def test_quantities_are_not_source_references(query):
    assert not is_result_reference(query)
    assert not is_source_list(query)
    assert extract_result_numbers(query) == []


def test_source_list_stops_before_quantity():
    query = "Summarize sources 1, 3, and 5 in 2 sentences"
    assert not is_source_list(query)
    assert extract_result_numbers(query) == [1, 3, 5]


@pytest.mark.parametrize(("query", "numbers", "question"), [
    ("Quellen 1, 3: Wer leitet die Firma?", [1, 3], "Wer leitet die Firma?"),
    ("Source 2: does it cite source 5?", [2], "does it cite source 5?"),
    ("sources 1 and 2: what do my documents say about site:example.com", [1, 2],
     "what do my documents say about site:example.com"),
    ("Quelle 4: was weißt du noch über mich", [4], "was weißt du noch über mich"),
])
def test_question_about_chosen_sources(query, numbers, question):
    assert source_question(query) == question
    assert extract_result_numbers(query) == numbers
    assert session_route(query) is SessionRoute.RESULT


@pytest.mark.parametrize("query", ["Ergebnis 3:1", "source: 2", "Quellen 1, 3", "was sagt Quelle 2: nichts?"])
def test_other_colons_are_not_source_questions(query):
    assert source_question(query) is None
