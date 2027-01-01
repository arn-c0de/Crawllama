"""Rendering must preserve the references used to look up stored pages."""

from types import SimpleNamespace

import pytest

from core.agent.context_builder import ContextBuilder
from core.agent.result_formatting import (
    compact_search_results,
    format_result_context,
    format_search_results_with_links,
    format_source_urls,
)

_HIT = {"url": "https://example.org", "title": "Title", "snippet": "Text"}


def _builder(results):
    return ContextBuilder(SimpleNamespace(session=SimpleNamespace(last_search_results=results)))


def test_renderers_keep_session_numbering_and_layout():
    results = [None, {"url": []}, {}, _HIT]
    builder = _builder(results)
    assert format_source_urls(results) == (
        "\n\n═══ Source Reference ═══\n\n[4] https://example.org\n    → Title\n"
    )
    assert format_search_results_with_links(results) == (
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
    assert format_source_urls(results) == ""
    assert format_search_results_with_links(results) == "No search results found."
    assert builder._search_results_context_sections() == []


def test_compaction_validates_fields_and_deduplicates_before_limiting():
    first = {"url": " https://example.org ", "title": [], "snippet": 1}
    second = {"url": "https://b.example", "title": "x" * 300, "snippet": " two words "}
    raw = [None, {"url": 5}, first, _HIT, second, {"url": "https://c.example"}]
    assert compact_search_results(raw, 2, 5) == [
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


def test_presentation_masks_credentials_without_changing_the_fetch_target():
    url = "https://account:fixture-secret@example.org/?lang=en;sig=fixture-signature#contact"
    results = compact_search_results([{**_HIT, "url": url}])
    assert results[0]["url"] == url
    visible = format_source_urls(results)
    assert "https://example.org/?lang=en;sig=***REDACTED***#contact" in visible
    assert "fixture-secret" not in visible
    assert "fixture-signature" not in visible


@pytest.mark.parametrize("directories_only", [True, False])
def test_company_report_and_session_share_visible_numbering(make_agent, monkeypatch, directories_only):
    from core.osint import CompanyIntelligence

    agent = make_agent()
    directories = [{"title": "Dir", "url": f"https://northdata.de/{i}"} for i in range(5)]
    business = [] if directories_only else [
        {"title": f"Source {i}", "url": f"https://example.org/{i}"} for i in range(12)
    ]
    data = {"sources_by_category": {"profile": directories, "business": business, "risk": business}}
    monkeypatch.setattr(CompanyIntelligence, "analyze_company", lambda *_: data)
    monkeypatch.setattr(agent.osint_flow, "_init_compliance", lambda _: object())
    monkeypatch.setattr(agent.osint_flow, "_check_osint_compliance", lambda *_: None)
    monkeypatch.setattr(agent.osint_flow, "_append_usage_stats", lambda _: [])
    report = agent.osint_flow.handle_company_query("Example")
    expected = directories[:3] if directories_only else business[:10]
    assert [row["url"] for row in agent.session.last_search_results] == [s["url"] for s in expected]
    assert [line.strip() for line in report.splitlines() if line.startswith("   https:")] == [
        s["url"] for s in expected
    ]
    for i, row in enumerate(expected, 1):
        assert agent.query(f"<quelle {i}").endswith(row["url"])


@pytest.mark.parametrize("operator", [False, True])
def test_search_replaces_only_the_active_sessions_sources(make_agent, tmp_path, monkeypatch, operator):
    from core.agent.session import SessionManager

    agent = make_agent()
    previous = agent.session
    previous.set_search_results([_HIT], "old")
    agent.session = SessionManager(tmp_path / "other.json")
    replies = iter([[_HIT, _HIT], []])
    monkeypatch.setattr("tools.web_search.search_with_fallback", lambda *a, **k: next(replies))

    def search(query):
        if operator:
            return agent.osint_flow._execute_osint_search(query, SimpleNamespace())
        return agent.tools_flow.execute_web_search(query, query)

    assert search("first")
    assert agent.session.last_search_results == [_HIT]
    agent.session.loaded_pages_cache[1] = {"content": "previous page"}
    assert not search("second")
    assert agent.session.last_search_query == "second"
    assert not agent.session.last_search_results and not agent.session.loaded_pages_cache
    assert previous.last_search_results == [_HIT] and previous.last_search_query == "old"


def test_empty_phone_search_invalidates_previous_pages_only_if_attempted(make_agent, monkeypatch):
    agent = make_agent()
    session = agent.session
    session.set_search_results([_HIT], "old")
    session.loaded_pages_cache[1] = {"content": "previous page"}
    monkeypatch.setattr("tools.web_search.web_search", lambda *a, **k: [])
    agent.osint_flow._search_phone_online({"variations": []})
    assert session.last_search_results == [_HIT]
    agent.osint_flow._search_phone_online({"input": "test", "variations": ["test"]})
    assert session.last_search_query == "phone:test"
    assert not session.last_search_results and not session.loaded_pages_cache
