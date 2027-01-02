"""The MCP server offers the agent's tools under the same rules as the CLI."""
import asyncio
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

pytest.importorskip("mcp")

import mcp_server
from tools import tool_registry


def call(server, name, arguments):
    from mcp import Client

    async def run():
        async with Client(server) as client:
            tools = {tool.name for tool in (await client.list_tools()).tools}
            result = await client.call_tool(name, arguments)
            return tools, result.content[0].text

    return asyncio.run(run())


def test_search_tools_run_with_the_current_settings(monkeypatch):
    search = Mock(return_value=[{"title": "Hit", "url": "https://example.com", "snippet": "Text"}])
    monkeypatch.setattr(tool_registry, "search_with_fallback", search)
    config = {"rag": {"enabled": False}, "osint": {"enabled": False}, "search": {"max_results": 3}}
    tools, text = call(mcp_server.build_server(config), "web_search", {"query": "example"})
    assert tools == {"web_search", "read_page", "wiki_lookup"}
    assert "https://example.com" in text
    assert search.call_args.kwargs["max_results"] == 3


@pytest.mark.parametrize("accepted,allowed,expected", [
    (False, True, "terms"), (True, False, "quota used up"), (True, True, "report for example.com"),
])
def test_osint_lookup_respects_terms_and_quotas(monkeypatch, accepted, allowed, expected):
    compliance = Mock()
    compliance.check_terms_accepted.return_value = accepted
    compliance.check_query.return_value = (allowed, "quota used up")
    module = SimpleNamespace(analyze=Mock(return_value={}), format=lambda _: "report for example.com")
    monkeypatch.setattr("core.osint.OSINTCompliance", lambda config: compliance)
    monkeypatch.setattr("core.osint.module.intel_module", lambda name: module)
    _, text = call(mcp_server.build_server({"rag": {"enabled": False}}), "osint_lookup",
                   {"kind": "domain", "value": "example.com"})
    assert expected in text
    assert module.analyze.called is (accepted and allowed)
    if accepted:
        compliance.check_query.assert_called_once_with("example.com", "default", "general_osint")
