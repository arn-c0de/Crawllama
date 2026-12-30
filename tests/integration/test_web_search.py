"""Tests for web search functionality."""
from unittest.mock import MagicMock

from tools.web_search import format_search_results, web_search


def test_web_search_returns_results(monkeypatch, live_services):
    if not live_services:
        client = MagicMock()
        client.return_value.__enter__.return_value.text.return_value = [
            {"title": "<b>Python</b>", "href": "https://example.org/python", "body": "Programming"},
            {"title": "Missing address"},
        ]
        monkeypatch.setattr("tools.web_search.DDGS", client)

    results = web_search("Python programming", max_results=3)
    assert isinstance(results, list)
    assert len(results) <= 3
    for hit in results:
        assert {"title", "url", "snippet"} <= hit.keys()
    if not live_services:
        assert results == [{"title": "Python", "url": "https://example.org/python", "snippet": "Programming"}]


def test_web_search_empty_query():
    """Test web search with empty query."""
    results = web_search("", max_results=3)
    assert isinstance(results, list)


def test_format_search_results():
    """Test formatting of search results."""
    results = [
        {
            "title": "Test Title",
            "url": "https://test.example.com",
            "snippet": "Test snippet"
        }
    ]

    formatted = format_search_results(results)
    assert "Test Title" in formatted
    # Check exact URL line in formatted output
    assert "   URL: https://test.example.com" in formatted  # lgtm[py/incomplete-url-substring-sanitization]
    assert "Test snippet" in formatted


def test_format_empty_results():
    """Test formatting empty results."""
    formatted = format_search_results([])
    assert "No search results" in formatted
