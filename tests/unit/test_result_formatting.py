"""Rendering must preserve the references used to look up stored pages."""

from types import SimpleNamespace

import pytest

from core.agent.context_builder import ContextBuilder
from core.agent.result_formatting import compact_search_results, format_result_context

_HIT = {"url": "https://example.org", "title": "Title", "snippet": "Text"}


def _builder(results):
    return ContextBuilder(SimpleNamespace(session=SimpleNamespace(last_search_results=results)))


def test_renderers_keep_session_numbering_and_layout():
    results = [None, {"url": []}, {}, _HIT]
    builder = _builder(results)
    assert builder._append_source_urls() == (
        "\n\n═══ Source Reference ═══\n\n[4] https://example.org\n    → Title\n"
    )
    assert builder._format_search_results_with_links(results) == (
        "Search Results:\n\n[4] Title\n    URL: https://example.org\n    Text\n"
    )
    assert builder._search_results_context_sections() == [{
        "label": "Search results",
        "content": "Available search results (references):\n[4] Title\nURL: https://example.org\nText",
        "priority": 2,
    }]


@pytest.mark.parametrize("results", [[], None, [3, {"url": " "}]])
def test_no_empty_section_headers(results):
    builder = _builder(results)
    assert builder._append_source_urls() == ""
    assert builder._format_search_results_with_links(results) == "No search results found."
    assert builder._search_results_context_sections() == []


def test_compaction_validates_fields_and_deduplicates_before_limiting():
    first = {"url": " https://example.org ", "title": [], "snippet": 1}
    second = {"url": "https://b.example", "title": "x" * 300, "snippet": " two words "}
    raw = [None, {"url": 5}, first, _HIT, second, {"url": "https://c.example"}]
    assert _builder([])._compact_search_results(raw, 2, 5) == [
        {"url": _HIT["url"], "title": "No Title", "snippet": ""},
        {"url": second["url"], "title": "x" * 220, "snippet": "two..."},
    ]
    assert first["url"].startswith(" ")
    assert len(second["title"]) == 300


@pytest.mark.parametrize("limit", [0, -1])
def test_nonpositive_limits(limit):
    assert compact_search_results([_HIT], max_results=limit) == []
    assert compact_search_results([_HIT], max_snippet_chars=limit)[0]["snippet"] == ""


def test_followup_limits_refer_to_original_positions():
    results = [None] * 14 + [dict(_HIT, snippet="x" * 200), _HIT]
    context = format_result_context(results)
    assert "[15] Title" in context
    assert "[16]" not in context
    assert context.splitlines()[-1] == "x" * 150
