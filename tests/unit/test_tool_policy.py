"""Tool opt-outs take priority over requested complexity and escalation."""
from unittest.mock import Mock

import pytest
from pydantic import ValidationError

from api import runtime
from api.models import AdaptiveQueryRequest, QueryRequest
from api.routers.query import adaptive_query_endpoint, query_endpoint
from core.adaptive_hops import AdaptiveHopManager
from core.adaptive_integration import AdaptiveQueryProcessor
from core.agent.intents import SessionRoute, session_route


@pytest.mark.parametrize("model", [QueryRequest, AdaptiveQueryRequest])
def test_normalization_before_routing_and_validation(model):
    request = model(query="  compare my \x00\n documents   with other sources ")
    assert request.query == "compare my documents with other sources"
    assert session_route(request.query) == SessionRoute.DOCUMENTS
    assert request.use_tools is True
    for invalid in ("\x00", "x " * 5000):
        with pytest.raises(ValidationError):
            model(query=invalid)


@pytest.mark.parametrize(("use_tools", "enable_web"), [(True, False), (False, True)])
@pytest.mark.parametrize("query", ["Compare A and B", "quelle 2", "my documents"])
def test_adaptive_tool_opt_out_cannot_escalate(query, use_tools, enable_web):
    search = Mock(enable_web=enable_web)
    search.query.return_value = "weak"
    graph = Mock()
    manager = AdaptiveHopManager(llm=Mock())
    manager.should_escalate = Mock(side_effect=AssertionError)
    result = AdaptiveQueryProcessor(search, graph, manager).process_query(
        query, use_tools=use_tools, force_complexity="high", enable_escalation=True
    )
    search.query.assert_called_once_with(query, use_tools=False)
    assert not result["strategy"]["use_tools"]
    assert not result["strategy"]["use_multihop"]
    assert result["metadata"]["attempts"] == 1
    graph.query.assert_not_called()


@pytest.mark.asyncio
async def test_adaptive_endpoint_passes_tool_policy_to_processor(monkeypatch):
    agent = Mock(enable_web=True)
    agent.query.return_value = "weak"
    graph = Mock()
    processor = AdaptiveQueryProcessor(agent, graph, AdaptiveHopManager(llm=None))
    monkeypatch.setattr(runtime, "agent", agent)
    monkeypatch.setattr(runtime, "sessions", None)
    monkeypatch.setattr(runtime, "adaptive_query_processor", processor)
    request = AdaptiveQueryRequest(query="question", use_tools=False, force_complexity="high")
    response = await adaptive_query_endpoint(request, "dev")
    assert response.answer == "weak" and response.strategy["use_tools"] is False
    agent.query.assert_called_once_with("question", use_tools=False)
    graph.query.assert_not_called()


@pytest.mark.asyncio
async def test_standard_endpoint_respects_disabled_web_agent(monkeypatch):
    agent = Mock(enable_web=False)
    agent.query.return_value = "direct"
    graph = Mock()
    monkeypatch.setattr(runtime, "agent", agent)
    monkeypatch.setattr(runtime, "sessions", None)
    monkeypatch.setattr(runtime, "multihop_agent", graph)
    result = await query_endpoint(QueryRequest(query="question", use_multihop=True), "dev")
    assert result.answer == "direct"
    agent.query.assert_called_once_with("question", use_tools=False)
    graph.query.assert_not_called()
