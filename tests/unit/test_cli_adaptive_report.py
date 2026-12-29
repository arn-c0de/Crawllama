"""User-facing confidence and fallback details in the interactive report."""
from io import StringIO

import pytest
from rich.console import Console

import main


def render_report(monkeypatch, *, confidence=None, fallback=None):
    output = StringIO()
    monkeypatch.setattr(main, "console", Console(file=output, width=120))
    main._print_adaptive_report({
        "strategy": {"complexity": "high", "agent_type": "MultiHopReasoningAgent", "reasoning": []},
        "metadata": {"attempts": 2, "elapsed_time": 1.5, "fallback": fallback},
        "confidence": confidence,
    })
    return output.getvalue()


def test_zero_confidence_is_visible(monkeypatch):
    assert "Confidence: 0.00%" in render_report(monkeypatch, confidence=0)
    assert "Confidence:" not in render_report(monkeypatch)


@pytest.mark.parametrize(("code", "message"), [
    ("multihop_empty", "SearchAgent generated a new answer."),
    ("multihop_reused", "Restored the previous SearchAgent answer."),
])
def test_report_distinguishes_new_and_restored_answers(monkeypatch, code, message):
    output = render_report(monkeypatch, fallback=code)
    assert f"Fallback: {message}" in output
    assert code not in output


def test_unknown_fallback_is_not_printed(monkeypatch):
    output = render_report(monkeypatch, fallback="[red]private details[/red]")
    assert "private details" not in output
    assert "Fallback:" not in output
