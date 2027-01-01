"""Token-usage collector.

Aggregates ``llm.completed`` events (emitted by the instrumented Ollama and
cloud clients, or by a fake in tests) into total input/output tokens and the
number of LLM calls. The token source is reported as ``provider`` when every
contributing event carried provider-reported usage, otherwise ``estimated`` —
so a run never silently mixes measured and guessed token counts (plan §17, §19).
"""

from __future__ import annotations

from dataclasses import dataclass

from arena.collectors.latency import LLM_EVENT
from arena.schema import Event


@dataclass
class UsageTotals:
    llm_calls: int = 0
    tokens_in: int = 0
    tokens_out: int = 0
    peak_call_tokens: int = 0  # input + output of the largest single call
    token_source: str | None = None  # "provider" | "estimated" | None


def collect_usage(events: list[Event]) -> UsageTotals:
    """Sum token usage across all ``llm.completed`` events in *events*."""
    totals = UsageTotals()
    sources: set[str] = set()
    saw_any = False
    for e in events:
        if e.name != LLM_EVENT:
            continue
        totals.llm_calls += 1
        attrs = e.attributes
        ti = attrs.get("gen_ai.usage.input_tokens")
        to = attrs.get("gen_ai.usage.output_tokens")
        if ti is not None:
            totals.tokens_in += int(ti)
        if to is not None:
            totals.tokens_out += int(to)
        totals.peak_call_tokens = max(totals.peak_call_tokens, int(ti or 0) + int(to or 0))
        reported = ti is not None or to is not None
        saw_any = saw_any or reported
        if reported:
            sources.add(str(attrs.get("arena.token_source") or "unknown"))
        elif e.status == "ok":  # an answered call is missing from the totals
            sources.add("unknown")

    if not saw_any:
        totals.token_source = None
    elif sources == {"provider"}:
        totals.token_source = "provider"  # nosec B105 - provenance label, not a credential
    else:
        # any missing/mixed/estimated source degrades the whole run to estimated
        totals.token_source = "estimated"  # nosec B105 - provenance label, not a credential
    return totals
