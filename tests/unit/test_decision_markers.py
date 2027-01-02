"""Malformed decisions should not accidentally trigger further searches."""

from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from core.decision_markers import parse_marker_flag, parse_marker_score
from core.langgraph_agent import MultiHopReasoningAgent


@pytest.mark.parametrize("reply", [
    "INCOMPLETE: NO", "COMPLETE:", "COMPLETE: maybe", "COMPLETE: YES/NO", "COMPLETE: NO or YES",
])
@pytest.mark.parametrize("default", [True, False])
def test_unusable_flag_preserves_default(reply, default):
    assert parse_marker_flag(reply, "COMPLETE:", default) is default


def test_markdown_decision_with_explanation():
    assert not parse_marker_flag("**Complete:** No, missing details.", "COMPLETE:", True)


@pytest.mark.parametrize(("score", "expected"), [
    ("1%", .01), ("0.8 percent", .008), ("1", 1), (".85", .85), ("-30", 0), ("8 / 10", .8),
    ("80/0", .37), ("80 / -10", .37), ("80/", .37), ("8.5.2", .37), ("9" * 400, .37),
])
def test_score_boundaries_and_invalid_values(score, expected):
    assert parse_marker_score(f"Quality: {score}", "QUALITY:", .37) == pytest.approx(expected)


def test_malformed_completion_stops_analysis_and_critique():
    agent = MultiHopReasoningAgent.__new__(MultiHopReasoningAgent)
    agent.llm = SimpleNamespace(generate=Mock(return_value="COMPLETE: unsure\nQUALITY: 3/0"))
    agent._truncate_context = Mock(return_value="")
    agent.confidence_threshold = .7
    state = {"query": "Q", "context": [], "answer": "A", "current_step": 1, "max_steps": 3, "reasoning_path": []}
    agent._analyze_node(state)
    assert agent._should_continue_search(state) == "synthesize"
    agent._critique_node(state)
    assert agent._should_improve(state) == "end"
    assert state["confidence"] == .5
