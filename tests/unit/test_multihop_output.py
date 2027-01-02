"""Only completed multi-hop answers are eligible for session history."""

from unittest.mock import Mock

import pytest

from core.agent.constants import EMPTY_ANSWER_NOTICE, LLM_FAILURE_ANSWER
from core.langgraph_agent import MultiHopReasoningAgent


@pytest.fixture
def agent():
    instance = MultiHopReasoningAgent.__new__(MultiHopReasoningAgent)
    instance.max_hops = 3
    instance.graph = Mock()
    return instance


@pytest.mark.parametrize("final_state", [
    None, {}, {"answer": None}, {"answer": "  "}, {"answer": ["partial"]},
    {"answer": EMPTY_ANSWER_NOTICE}, {"answer": LLM_FAILURE_ANSWER},
    {"answer": "partial", "error": "failed"},
    {"answer": "partial", "__interrupt__": ["waiting"]},
])
def test_bad_graph_result_returns_generic_failure(agent, final_state):
    agent.graph.invoke.return_value = final_state
    result = agent.query("Question")
    assert result["error"] is True
    assert result["answer"] == "The multi-hop reasoning failed. Please try again."
    assert result["confidence"] == 0
    assert "refused" not in result


@pytest.mark.parametrize("generations", [
    [None],
    ["COMPLETE: NO", None],
    ["COMPLETE: YES", LLM_FAILURE_ANSWER],
    ["COMPLETE: YES", "partial", {"bad": True}],
])
def test_failed_generation_never_leaves_a_partial_answer(agent, generations, monkeypatch):
    agent.enable_critique = True
    agent.llm = Mock()
    agent.llm.generate.side_effect = generations
    agent._truncate_context = Mock(return_value="context")
    agent._search_into_state = Mock(return_value=True)
    monkeypatch.setattr("core.langgraph_agent.consult_plugin_tools", lambda *_: None)
    agent.graph = agent._build_graph()
    result = agent.query("Question")
    assert result["error"] is True
    assert "partial" not in result["answer"]
    assert result["reasoning_path"] == ["Error: ValueError"]
    agent._search_into_state.assert_called_once()


@pytest.mark.parametrize(("generations", "answer"), [
    (["", "answer", "COMPLETE: YES"], "answer"),
    (["COMPLETE: NO", "  ", "answer", "COMPLETE: YES"], "answer"),
    (["COMPLETE: YES", "answer", ""], "answer"),
])
def test_empty_decision_still_answers_from_the_evidence(agent, generations, answer, monkeypatch):
    """Thinking models can spend the whole budget of a helper call and return nothing."""
    agent.enable_critique = True
    agent.confidence_threshold = .7
    agent.llm = Mock()
    agent.llm.generate.side_effect = generations
    agent._truncate_context = Mock(return_value="context")
    agent._search_into_state = Mock(return_value=True)
    monkeypatch.setattr("core.langgraph_agent.consult_plugin_tools", lambda *_: None)
    agent.graph = agent._build_graph()
    result = agent.query("Question")
    assert result["answer"] == answer and not result.get("error")
    agent._search_into_state.assert_called_once()


def test_only_privacy_refusals_are_marked(agent):
    result = agent.query("private address of Max Mustermann")
    assert result["refused"] is True
    assert "error" not in result
    agent.graph.invoke.assert_not_called()

    agent.graph.invoke.return_value = {"answer": "completed"}
    result = agent.query("Question")
    assert result["answer"] == "completed"
    assert "error" not in result and "refused" not in result
