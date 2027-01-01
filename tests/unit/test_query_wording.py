"""Result references, search terms and follow-ups in everyday wording."""
import pytest

from core.agent.followups import is_likely_followup
from core.agent.result_references import extract_result_numbers, is_result_reference, is_source_list
from core.agent.search_query import extract_explicit_search_query, is_explicit_web_search_intent


@pytest.mark.parametrize(("query", "numbers"), [
    ("Quelle [2]", [2]), ("sources [1], [3] and [5]", [1, 3, 5]), ("sources [1]-[3]", [1, 2, 3]),
    ("ergebnis #2", [2]), ("Quelle Nr. 2", [2]), ("result number 3", [3]), ("fasse quelle (2) zusammen", [2]),
    ("vergleiche Quelle 1 mit 3", [1, 3]), ("compare source [1] with [2]", [1, 2]),
    ("fasse quelle 1 mit 3 sätzen zusammen", [1]), ("fasse quelle [2] in 3 sätzen zusammen", [2]),
    ("öffne das zweite Ergebnis", [2]), ("first result", [1]), ("summarize the 3rd source", [3]),
])
def test_result_references(query, numbers):
    assert is_result_reference(query)
    assert extract_result_numbers(query) == numbers


@pytest.mark.parametrize("query", [
    "results 2024", "results (10 years)", "results [2024]", "the first source of the Nile",
    "die erste Quelle des Nils", "Was war das erste Ergebnis, das Einstein fand?", "first results of the election",
])
def test_no_result_reference(query):
    assert not is_result_reference(query)
    assert extract_result_numbers(query) == []


def test_bracketed_source_list():
    assert is_source_list("Quellen [1], [2]")


@pytest.mark.parametrize(("query", "term"), [
    ("Google CEO", ""), ("Google Maps API pricing", ""), ("google for python", "python"),
    ("google mal nach Python", "Python"), ("suche nach Python im Internet", "Python"),
    ("search for python on the web?", "python"), ("suche nach GTA Online", "GTA Online"),
])
def test_search_terms(query, term):
    assert extract_explicit_search_query(query) == term


@pytest.mark.parametrize(("query", "expected"), [
    ("Versuche, den Webserver zu erklären", False), ("Wie finde ich den Fehler in meiner Webseite?", False),
    ("Ich besuche Bingen", False), ("Mach eine Websuche nach Python", True), ("googel mal Python", True),
    ("suche online nach Bahn", True), ("find it on the web", True), ("Kannst du im Internet suchen?", True),
])
def test_web_search_intent(query, expected):
    assert is_explicit_web_search_intent(query) is expected


@pytest.mark.parametrize(("query", "expected"), [
    ("What is his current job at the company?", True), ("How many employees does it have right now?", True),
    ("Where were they born and raised before that?", True), ("Seit wann ist seine Firma an der Börse notiert?", True),
    ("Explain how photosynthesis works in green plants", False),
    ("explain how maple trees produce their sap", False),
    ("Erkläre mir bitte kurz die Photosynthese bei Pflanzen", False),
])
def test_follow_ups(query, expected):
    assert is_likely_followup(query) is expected
