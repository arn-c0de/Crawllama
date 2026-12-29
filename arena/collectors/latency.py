"""Latency collector.

Derives run-local timing from the event stream. The arena deliberately does not
use the process-global ``PerformanceTracker`` as its source of truth (plan §17):
it uses run-scoped durations captured on each event.
"""

from __future__ import annotations

from arena.schema import Event

#: event emitted once per finished LLM call
LLM_EVENT = "llm.completed"


def llm_duration_ns(events: list[Event]) -> int:
    """Total wall time spent in ``llm.completed`` events, in nanoseconds."""
    return sum(e.duration_ns for e in events if e.name == LLM_EVENT)
