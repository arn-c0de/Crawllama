"""Deterministic, CI-safe rules scoring.

Hard gates are evaluated first (execution success, substring inclusion/exclusion,
required structured fields, expected escalation/cache behaviour). Metric bounds
are checked separately. A scenario *passes* only when **every** hard gate and
**every** metric bound passes — a hard failure is never averaged away inside a
composite (plan §22).
"""

from __future__ import annotations

from typing import Any

from arena.schema import GateResult, MetricBundle, Scenario, ScenarioScore


def _metric_values(metrics: MetricBundle) -> dict[str, float]:
    """Flatten the metric bundle into a name → value lookup for bound checks."""
    values: dict[str, float] = {}
    for name in (
        "latency_ms",
        "coverage",
        "final_confidence",
        "hallucination_risk",
        "context_utilisation",
        "tool_calls",
        "escalation_attempts",
        "cost_usd",
    ):
        v = getattr(metrics, name, None)
        if v is not None:
            values[name] = float(v)
    if metrics.tokens_in is not None:
        values["tokens_in"] = float(metrics.tokens_in)
    if metrics.tokens_out is not None:
        values["tokens_out"] = float(metrics.tokens_out)
    for name, v in metrics.extra.items():
        values[name] = float(v)
    return values


def _success_gates(exp, metrics: MetricBundle) -> list[GateResult]:
    """Hard gate: execution success."""
    if exp.hard.success is None:
        return []
    return [
        GateResult(
            name="success",
            passed=metrics.success == exp.hard.success,
            detail=f"expected success={exp.hard.success}, got {metrics.success}"
            + (f" ({metrics.error})" if metrics.error else ""),
        )
    ]


def _substring_gates(exp, raw_output: str) -> list[GateResult]:
    """Hard gates: substring inclusion/exclusion."""
    gates = []
    for needle in exp.hard.must_include:
        found = needle in raw_output
        gates.append(
            GateResult(
                name=f"must_include:{needle}",
                passed=found,
                detail=f"'{needle}' {'found' if found else 'missing'} in output",
            )
        )
    for needle in exp.hard.must_not_include:
        present = needle in raw_output
        gates.append(
            GateResult(
                name=f"must_not_include:{needle}",
                passed=not present,
                detail=f"'{needle}' {'present' if present else 'absent'}",
            )
        )
    return gates


def _field_gates(exp, structured_output: dict[str, Any]) -> list[GateResult]:
    """Hard gates: required structured fields."""
    gates = []
    for field_name, required in exp.hard.expected_fields.items():
        if not required:
            continue
        present = bool(structured_output.get(field_name))
        gates.append(
            GateResult(
                name=f"field:{field_name}",
                passed=present,
                detail=f"structured field '{field_name}' {'present' if present else 'missing/falsy'}",
            )
        )
    return gates


def _escalation_gates(exp, metrics: MetricBundle) -> list[GateResult]:
    """Hard gates: escalation behaviour."""
    esc = exp.escalation
    if esc is None:
        return []
    gates = []
    if esc.happened is not None:
        got = bool(metrics.escalated)
        gates.append(
            GateResult(
                name="escalation.happened",
                passed=got == esc.happened,
                detail=f"expected escalated={esc.happened}, got {got}",
            )
        )
    if esc.final_complexity is not None:
        got_c = metrics.final_complexity
        gates.append(
            GateResult(
                name="escalation.final_complexity",
                passed=got_c == esc.final_complexity,
                detail=f"expected final_complexity={esc.final_complexity}, got {got_c}",
            )
        )
    if esc.min_attempts is not None:
        got_a = metrics.escalation_attempts or 0
        gates.append(
            GateResult(
                name="escalation.min_attempts",
                passed=got_a >= esc.min_attempts,
                detail=f"expected >= {esc.min_attempts} attempts, got {got_a}",
            )
        )
    return gates


def _cache_gates(exp, metrics: MetricBundle) -> list[GateResult]:
    """Hard gates: cache behaviour."""
    cache = exp.cache
    if cache is None:
        return []
    gates = []
    if cache.hit is not None:
        got_h = bool(metrics.cache_hit)
        gates.append(
            GateResult(
                name="cache.hit",
                passed=got_h == cache.hit,
                detail=f"expected cache hit={cache.hit}, got {got_h}",
            )
        )
    if cache.miss is not None:
        got_m = metrics.cache_hit is False
        gates.append(
            GateResult(
                name="cache.miss",
                passed=got_m == cache.miss,
                detail=f"expected cache miss={cache.miss}, got {got_m}",
            )
        )
    return gates


def _tool_gates(exp, structured_output: dict[str, Any]) -> list[GateResult]:
    """Hard gates: which tools the agent called (``structured_output.tool_trace``)."""
    tools = exp.tools
    if tools is None:
        return []
    trace = [str(t) for t in structured_output.get("tool_trace") or []]
    used = set(trace)
    shown = ", ".join(trace) or "none"
    gates = []
    for name in tools.must_use:
        gates.append(GateResult(name=f"tools.must_use:{name}", passed=name in used,
                                detail=f"trace: {shown}"))
    if tools.any_of:
        gates.append(GateResult(name="tools.any_of:" + "|".join(tools.any_of),
                                passed=bool(used & set(tools.any_of)), detail=f"trace: {shown}"))
    for name in tools.must_not_use:
        gates.append(GateResult(name=f"tools.must_not_use:{name}", passed=name not in used,
                                detail=f"trace: {shown}"))
    if tools.none is not None:
        gates.append(GateResult(name="tools.none", passed=(not trace) == tools.none,
                                detail=f"expected no tools={tools.none}, trace: {shown}"))
    if tools.max_calls is not None:
        gates.append(GateResult(name="tools.max_calls", passed=len(trace) <= tools.max_calls,
                                detail=f"{len(trace)} calls (max {tools.max_calls})"))
    return gates


def _metric_bound_checks(exp, metrics: MetricBundle) -> list[GateResult]:
    """Metric bounds (min/max per named metric); unmeasured metrics fail."""
    checks = []
    values = _metric_values(metrics)
    for name, bound in exp.metrics.items():
        if name not in values:
            checks.append(
                GateResult(name=f"metric:{name}", passed=False, detail=f"metric '{name}' not measured")
            )
            continue
        v = values[name]
        ok = True
        parts = []
        if bound.min is not None:
            ok = ok and v >= bound.min
            parts.append(f">= {bound.min}")
        if bound.max is not None:
            ok = ok and v <= bound.max
            parts.append(f"<= {bound.max}")
        checks.append(
            GateResult(name=f"metric:{name}", passed=ok, detail=f"{name}={v:g} (need {' and '.join(parts) or 'any'})")
        )
    return checks


def score_scenario(
    scenario: Scenario,
    metrics: MetricBundle,
    raw_output: str,
    structured_output: dict[str, Any],
) -> ScenarioScore:
    exp = scenario.expect
    gates = [
        *_success_gates(exp, metrics),
        *_substring_gates(exp, raw_output),
        *_field_gates(exp, structured_output),
        *_escalation_gates(exp, metrics),
        *_cache_gates(exp, metrics),
        *_tool_gates(exp, structured_output),
    ]
    metric_checks = _metric_bound_checks(exp, metrics)

    passed = all(g.passed for g in gates) and all(m.passed for m in metric_checks)
    return ScenarioScore(passed=passed, gates=gates, metric_checks=metric_checks)
