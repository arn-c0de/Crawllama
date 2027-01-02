"""Contracts the type checker pointed at: each of these failed before its fix."""

from types import SimpleNamespace

from arena.drivers._fakes import FakeLLM
from arena.drivers.base import DriverContext
from arena.drivers.tool import ToolDriver
from arena.events import EventCollector, emit_event
from arena.scoring.judge import Judge, PairwiseResult
from core.llm_protocol import LLMClient


def test_fake_llm_is_a_complete_llm_client():
    """An agent may close its client; the fake must offer every protocol member."""
    fake = FakeLLM("answer")
    assert isinstance(fake, LLMClient)
    fake.close()
    assert fake.generate("question") == "answer"


def test_emit_event_keeps_dotted_attributes_and_status():
    with EventCollector("scenario") as collector:
        emit_event("agent.completed", {"arena.driver": "mock", "matched": 2}, status="error")

    (event,) = collector.events
    assert event.name == "agent.completed"
    assert event.status == "error"
    assert event.attributes == {"arena.driver": "mock", "matched": 2}


def test_blind_pairwise_without_a_winner_counts_as_failed(monkeypatch):
    """A verdict that names no winner must not crash the comparison."""
    judge = Judge(lambda prompt: "")
    monkeypatch.setattr(judge, "pairwise", lambda *args: PairwiseResult(failed=False, winner=None))

    result = judge.pairwise_blind("question", "a", "b")

    assert result.failed is True
    assert result.winner == "tie"
    assert result.positional_disagreement is False


def test_invoke_tool_reports_a_tool_without_a_synchronous_function(monkeypatch, tmp_path):
    """A coroutine-only tool has ``func=None``; that is a failed run, not a TypeError."""
    import tools.tool_registry as tool_registry

    closed = []

    class Registry:
        def __init__(self, **kwargs):
            pass

        def get_tools(self):
            return [SimpleNamespace(name="web_search", func=None)]

        def close(self):
            closed.append(True)

    monkeypatch.setattr(tool_registry, "ToolRegistry", Registry)

    result = ToolDriver().run(
        {"op": "invoke_tool", "tool": "web_search", "input": "query"}, DriverContext(workdir=tmp_path)
    )

    assert result.success is False
    assert "web_search" in (result.error or "")
    assert closed == [True]
