"""route_query(): one routing decision, with the API's differences as arguments."""
from unittest.mock import Mock

import pytest

from core.agent import routing
from core.agent.routing import direct_route, route_query

# What /query-adaptive passes in addition to the request's own fields.
API = {"memory_commands": False, "adaptive_without_web": True, "measure_elapsed": True}


def _agent(enable_web: bool = True) -> Mock:
    agent = Mock(enable_web=enable_web)
    agent.query.return_value = "answer"
    agent.tools_flow.check_company_osint_intent.return_value = False
    return agent


@pytest.mark.parametrize(("query", "complexity", "use_tools"), [
    ("ip:8.8.8.8", "osint", True),
    ("zeige ergebnis 2", "result_reference", True),
    ("<summarize the last answer", "standard", False),
])
@pytest.mark.parametrize("options", [{}, API])
def test_session_and_osint_queries_bypass_adaptive_in_every_frontend(query, complexity, use_tools, options):
    agent, processor = _agent(), Mock()
    result = route_query(agent, processor, query, **options)
    agent.query.assert_called_once_with(query, use_tools=use_tools)
    processor.process_query.assert_not_called()
    assert result["strategy"]["complexity"] == complexity
    assert result["strategy"]["use_tools"] is use_tools
    assert result["strategy"]["agent_type"] == "SearchAgent"


def test_direct_route_leaves_ordinary_questions_to_the_adaptive_system():
    agent = _agent()
    assert direct_route(agent, "Compare A and B in detail") is None
    agent.query.assert_not_called()


def test_elapsed_time_is_reported_only_on_request(monkeypatch):
    clock = iter([10.0, 12.5])
    monkeypatch.setattr(routing.time, "monotonic", lambda: next(clock, 12.5))
    assert route_query(_agent(), Mock(), "ip:8.8.8.8", measure_elapsed=True)["metadata"]["elapsed_time"] == 2.5
    assert route_query(_agent(), Mock(), "ip:8.8.8.8")["metadata"]["elapsed_time"] == 0.0


@pytest.mark.parametrize(("force", "escalation", "expected"), [
    (None, None, True), ("high", None, False), ("high", True, True), (None, False, False),
])
def test_escalation_follows_the_forced_level_unless_stated(force, escalation, expected):
    processor = Mock()
    result = route_query(
        _agent(), processor, "Compare A and B", force_complexity=force, enable_escalation=escalation,
    )
    assert result is processor.process_query.return_value
    processor.process_query.assert_called_once_with(
        query="Compare A and B", force_complexity=force, enable_escalation=expected,
    )


@pytest.mark.parametrize(("use_web", "enable_web"), [(False, True), (True, False)])
@pytest.mark.parametrize("query", ["Compare A and B", "ip:8.8.8.8", "source 2"])
def test_without_web_the_frontends_differ(query, use_web, enable_web):
    # CLI and chat: the plain SearchAgent answers, the processor is not asked.
    agent, processor = _agent(enable_web), Mock()
    result = route_query(agent, processor, query, use_web=use_web)
    agent.query.assert_called_once_with(query, use_tools=False)
    processor.process_query.assert_not_called()
    assert result["strategy"]["reasoning"] == ["Web search disabled"]

    # API: the processor answers and receives the request's own tool flag.
    agent, processor = _agent(enable_web), Mock()
    result = route_query(agent, processor, query, use_web=use_web, force_complexity="high", enable_escalation=True, **API)
    assert result is processor.process_query.return_value
    processor.process_query.assert_called_once_with(
        query=query, force_complexity="high", enable_escalation=True, use_tools=use_web,
    )
    agent.query.assert_not_called()


def test_api_routes_through_the_processor_without_a_search_agent():
    processor = Mock()
    assert route_query(None, processor, "ip:8.8.8.8", **API) is processor.process_query.return_value


def test_memory_commands_run_only_where_allowed(monkeypatch):
    run = Mock(return_value="stored")
    monkeypatch.setattr(routing, "run_memory_command", run)
    agent, processor = _agent(), Mock()

    result = route_query(agent, processor, "remember note:abc")
    assert result["answer"] == "stored" and result["strategy"]["use_tools"] is False
    agent.query.assert_not_called()

    run.reset_mock()
    assert route_query(agent, processor, "remember note:abc", **API) is not result
    run.assert_not_called()


def test_missing_processor_falls_back_to_the_search_agent():
    agent = _agent()
    result = route_query(agent, None, "what is rust?")
    agent.query.assert_called_once_with("what is rust?")
    assert result["strategy"]["reasoning"] == ["Adaptive System not available"]
