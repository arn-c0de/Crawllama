"""Provider fallback and the shared options for web searches."""
from unittest.mock import MagicMock, Mock

import pytest

import tools.web_search as web
from tools import tool_registry
from tools.search_options import search_options


@pytest.mark.parametrize("brave", ["empty", "filtered", "error", "missing_key", "hit"])
def test_fallback_stops_at_first_usable_result(monkeypatch, brave):
    monkeypatch.setenv("BRAVE_API_KEY", "test")
    monkeypatch.setenv("SERPER_API_KEY", "test")
    resolve = Mock(wraps=web.resolve_query_settings)
    collect = Mock(return_value=[])
    monkeypatch.setattr(web, "resolve_query_settings", resolve)
    monkeypatch.setattr(web, "_collect_text_results", collect)
    monkeypatch.setattr(web, "filter_safe_urls", lambda urls: [u for u in urls if "blocked" not in u])
    get, post = Mock(), Mock()
    monkeypatch.setattr(web.requests, "get", get)
    monkeypatch.setattr(web.requests, "post", post)
    url = "https://blocked.test" if brave == "filtered" else "https://first.test"
    get.return_value.json.return_value = {"web": {"results": [] if brave == "empty" else [{"url": url}]}}
    if brave == "missing_key":
        monkeypatch.delenv("BRAVE_API_KEY")
    if brave == "error":
        get.side_effect = TimeoutError
    post.return_value.json.return_value = {"organic": [{"link": "https://second.test"}]}

    hits = web.search_with_fallback("example region:de-de ranking:osint", 4, safesearch="strict")
    resolve.assert_called_once()
    collect.assert_called_once_with("example", 4, "de-de", "strict", 10)
    if brave == "missing_key":
        get.assert_not_called()
    else:
        assert get.call_args.kwargs["params"] == {"q": "example", "count": 4}
    if brave == "hit":
        post.assert_not_called()
        assert hits[0]["url"] == "https://first.test"
    else:
        assert post.call_args.kwargs["json"] == {"q": "example", "num": 4}
        assert hits[0]["url"] == "https://second.test"


def test_registry_and_agent_use_current_settings(make_agent, monkeypatch):
    from cli import commands

    agent = make_agent()
    additional_registry = tool_registry.ToolRegistry(config=agent.config)
    monkeypatch.setattr(commands, "save_config", Mock(return_value=True))
    search = Mock(return_value=[])
    monkeypatch.setattr(web, "search_with_fallback", search)
    monkeypatch.setattr(tool_registry, "search_with_fallback", search)
    for region in ("de-de", "us-en"):
        options = dict(region=region, max_results=7, safesearch="strict", ranking_profile="auto")
        assert commands._commit_settings(agent, {**agent.config, "search": options})
        assert additional_registry.search_region == region
        assert additional_registry.max_results == 7
        assert additional_registry.ranking_profile == "auto"
        agent.tools_flow.execute_web_search("example", "example")
        agent.tool_registry._web_search_wrapper("example")
        additional_registry._web_search_wrapper("example")
        expected = {**options, "providers": ("duckduckgo", "brave", "serper"), "timeout": 10}
        assert [c.kwargs for c in search.call_args_list] == [expected] * 3
        search.reset_mock()


def test_domain_supplement_reuses_resolved_preferences(monkeypatch):
    resolve = Mock(wraps=web.resolve_query_settings)
    collect = Mock(side_effect=[
        [{"title": "other", "url": "https://other.example", "snippet": ""}],
        [{"title": "direct", "url": "https://example.org", "snippet": ""}],
    ])
    monkeypatch.setattr(web, "resolve_query_settings", resolve)
    monkeypatch.setattr(web, "_collect_text_results", collect)
    monkeypatch.setattr(web, "filter_safe_urls", lambda urls: urls)
    other = Mock(return_value=[])
    monkeypatch.setattr(web, "brave_search", other)
    monkeypatch.setattr(web, "serper_search", other)
    hits = web.search_with_fallback("example.org region:us-en ranking:osint", 1, safesearch="strict")
    resolve.assert_called_once()
    assert [c.args for c in collect.call_args_list] == [
        ("example.org", 1, "us-en", "strict", 10),
        ("site:example.org example.org", 1, "us-en", "strict", 10),
    ]
    assert [hit["url"] for hit in hits] == ["https://example.org"]
    other.assert_not_called()


@pytest.mark.parametrize(("primary", "fallbacks", "expected"), [
    ("serper", [], ["serper"]),
    ("Brave", ["BRAVE", "serper", "duckduckgo", "serper"], ["brave", "serper", "duckduckgo"]),
    ("duckduckgo", [], ["duckduckgo"]),
    ("unknown", ["brave"], []),
    ("brave", "serper", []),
    ("brave", ["unsupported"], []),
])
def test_configured_search_destinations_and_timeout(monkeypatch, primary, fallbacks, expected):
    calls = []
    monkeypatch.setenv("BRAVE_API_KEY", "test")
    monkeypatch.setenv("SERPER_API_KEY", "test")
    ddgs = MagicMock()
    ddgs.return_value.__enter__.return_value.text.side_effect = lambda *a, **k: calls.append("duckduckgo") or []
    monkeypatch.setattr(web, "DDGS", ddgs)

    def send(provider):
        def request(url, **kwargs):
            calls.append(provider)
            response = Mock()
            response.json.return_value = {}
            return response
        return Mock(side_effect=request)

    get, post = send("brave"), send("serper")
    monkeypatch.setattr(web.requests, "get", get)
    monkeypatch.setattr(web.requests, "post", post)
    config = {"search": {"provider": primary, "fallback_providers": fallbacks, "timeout": 2.5}}
    assert web.search_with_fallback("example", **search_options(config)) == []
    assert calls == expected
    for request in (get, post):
        if request.called:
            assert request.call_args.kwargs["timeout"] == 2.5
    if ddgs.called:
        assert ddgs.call_args.kwargs["timeout"] == 3


def test_supplement_failure_keeps_first_hit(monkeypatch):
    first = {"url": "https://other.example"}
    search = Mock(side_effect=[[first], TimeoutError])
    monkeypatch.setattr(web, "web_search", search)
    fallback = Mock()
    monkeypatch.setattr(web, "brave_search", fallback)
    assert web.search_with_fallback("example.org") == [first]
    assert search.call_count == 2
    fallback.assert_not_called()


@pytest.mark.parametrize("provider", ["duckduckgo", "brave", "serper"])
def test_malformed_and_blocked_rows_do_not_consume_the_limit_or_discard_other_hits(monkeypatch, provider):
    monkeypatch.setenv("BRAVE_API_KEY", "test")
    monkeypatch.setenv("SERPER_API_KEY", "test")
    blocked = "https://blocked.example/"
    address_key = {"duckduckgo": "href", "brave": "url", "serper": "link"}[provider]
    rows = [None, "invalid", {}, {"title": "Skipped", address_key: []}]
    rows.extend({address_key: url} for url in [
        "file:///example", "javascript:void(0)", "https://bad port/", "https://bad:90000",
        "https://user:pass@bad.example/", "https://bad[", blocked,
    ])
    rows.extend([
        {address_key: " https://one.example/ ", "title": "<b>One</b>"},
        {address_key: "https://one.example/", "title": "Duplicate"},
        {address_key: "https://two.example/", "title": None},
    ])
    ddgs = MagicMock()
    ddgs.return_value.__enter__.return_value.text.return_value = rows
    monkeypatch.setattr(web, "DDGS", ddgs)
    response = Mock()
    response.json.return_value = {"web": {"results": rows}, "organic": rows}
    monkeypatch.setattr(web.requests, "get", Mock(return_value=response))
    monkeypatch.setattr(web.requests, "post", Mock(return_value=response))
    monkeypatch.setattr(web, "filter_safe_urls", lambda urls: [u for u in urls if u != blocked])
    hits = web.search_with_fallback("example", providers=(provider,), max_results=2)
    assert [(hit["title"], hit["url"]) for hit in hits] == [
        ("One", "https://one.example/"), ("", "https://two.example/"),
    ]


@pytest.mark.parametrize("search", [web.web_search, web.brave_search, web.serper_search, web.search_with_fallback])
def test_nonpositive_limit_never_contacts_a_provider(search, monkeypatch):
    client = Mock()
    monkeypatch.setattr(web, "DDGS", client)
    monkeypatch.setattr(web.requests, "get", client)
    monkeypatch.setattr(web.requests, "post", client)
    for count in (0, -1):
        assert search("query", max_results=count) == []
    client.assert_not_called()
