"""Local document requests must stay on the local search route."""

from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from core.agent.constants import INJECTION_REFUSAL_MESSAGE
from core.agent.tools_flow import ToolsFlow


def _flow(rag=None):
    tools = [SimpleNamespace(name="web_search", func=Mock())]
    if rag is not None:
        tools.append(SimpleNamespace(name="rag_search", func=rag))
    agent = SimpleNamespace(tools=tools, _is_prompt_injection_attempt=lambda q: False)
    flow = ToolsFlow(agent)
    flow._plugin_tools = Mock(side_effect=AssertionError("unexpected plugin routing"))
    flow.extract_search_query = Mock(side_effect=AssertionError("unexpected LLM extraction"))
    flow.generate_final_answer = Mock(return_value="local answer")
    return flow


@pytest.mark.parametrize("query", [
    "Find the latest Wikipedia reference in my files",
    "Suche in meinen lokalen Dokumenten nach Ergebnis 1",
    "Look up https://example.com and https://example.org in MY DOCUMENTS",
])
def test_unavailable_rag_skips_all_external_routes(query):
    flow = _flow()
    assert flow.decide_which_tool(query) is None
    assert "Enable RAG" in flow.query_with_tools(query)
    assert flow.execute_tool_based_query(query) == ""
    flow.generate_final_answer.assert_not_called()


def test_local_lookup_receives_original_query_including_urls():
    query = "In my documents, find https://example.com for result 2"
    rag = Mock(return_value="local evidence")
    flow = _flow(rag)
    assert flow.query_with_tools(query) == "local answer"
    rag.assert_called_once_with(query)
    flow.generate_final_answer.assert_called_once_with(query, "local evidence")


@pytest.mark.parametrize("result", ["", "RAG search failed: private detail", "No relevant documents found."])
def test_failed_or_empty_search_does_not_generate_an_ungrounded_answer(result):
    flow = _flow(Mock(return_value=result))
    answer = flow.query_with_tools("Find my files")
    assert answer and "private detail" not in answer
    flow.generate_final_answer.assert_not_called()


def test_injection_guard_still_runs_first():
    rag = Mock()
    flow = _flow(rag)
    flow.agent._is_prompt_injection_attempt = lambda q: True
    assert flow.query_with_tools("Find my files") == INJECTION_REFUSAL_MESSAGE
    rag.assert_not_called()


def test_model_selected_rag_also_requires_evidence():
    rag = Mock(return_value="No relevant documents found.")
    flow = _flow(rag)
    flow.agent._is_connection_analysis = lambda q: False
    flow.agent._is_result_reference = lambda q: False
    flow.check_company_osint_intent = lambda q: False
    flow.decide_which_tool = Mock(return_value="rag_search")
    assert flow.query_with_tools("project milestones") == "No relevant documents found."
    flow.decide_which_tool.assert_called_once()
    rag.assert_called_once_with("project milestones")
    flow.generate_final_answer.assert_not_called()


def test_prompt_build_failure_does_not_discard_evidence_and_generate_anyway():
    from core.agent.constants import LLM_FAILURE_ANSWER

    agent = SimpleNamespace(
        context_manager=Mock(), context_limit_small=500, llm=Mock(), config={},
    )
    agent.context_manager.build_prompt.side_effect = ValueError("broken context")
    assert ToolsFlow(agent).generate_final_answer("question", "local evidence") == LLM_FAILURE_ANSWER
    agent.llm.generate.assert_not_called()
