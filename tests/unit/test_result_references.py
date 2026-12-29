"""List parsing and session routing must agree on numbered sources."""

import pytest

from core.agent.constants import extract_result_numbers, is_result_reference, is_source_list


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
