"""One-based search result selection and invalid stored page references."""

from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from core.agent.result_flow import ResultFlow
from core.agent.result_selection import comparison_targets, get_result, validate_result_numbers


def test_validate_all_numbers_or_none():
    assert validate_result_numbers([2, 1], 2) == ([2, 1], None)
    assert validate_result_numbers([1, 0, 3, True], 2) == (
        [], "Invalid results: ['0 (< 1)', '3 (> 2)', 'True (not integer)']. Available results: 1-2."
    )


@pytest.mark.parametrize("number", [0, -1, 2, True, "1", None])
def test_lookup_rejects_invalid_indices(number):
    assert get_result([{"title": "first"}], number) is None


def test_comparison_resolves_first_two_in_order():
    results = [{"url": "https://a.example"}, {"url": "https://b.example", "title": "B"}]
    assert comparison_targets(results, [2, 1, 3]) == ([
        {"url": "https://b.example", "title": "B", "number": 2},
        {"url": "https://a.example", "title": "", "number": 1},
    ], None)


def test_no_results_has_same_message_for_both_routes():
    flow = ResultFlow(SimpleNamespace(session=SimpleNamespace(last_search_results=[])))
    expected = "No previous search results available. Please perform a search first."
    assert flow._handle_result_reference("Quelle 1") == expected
    assert flow._handle_connection_analysis("compare results 1 and 2") == expected


@pytest.mark.parametrize("url", [None, "", "   ", 42])
def test_unusable_url_never_reaches_page_reader(url):
    results = [{"url": "https://a.example"}, {"url": url}]
    flow = ResultFlow(SimpleNamespace(session=SimpleNamespace(last_search_results=results)))
    flow._fetch_and_cache_page = Mock()
    assert flow._handle_result_reference("source 2") == "Error accessing result #2."
    assert flow._load_one_result_page(2)["ok"] is False
    assert flow._resolve_connection_targets("compare sources 1 and 2") == ([], "Error accessing result #2.")
    flow._fetch_and_cache_page.assert_not_called()
