"""Before/after comparison and regression gating (plan §11, §21, §22).

Comparability is *field-specific*. A comparison varies exactly one dimension and
requires the others to match:

    code comparison  (before/after regression): code varies; model, scenarios,
                     scorer and evidence must match.
    model comparison (A/B):                      model varies; code, scenarios,
                     scorer and evidence must match.

If a required-equal dimension differs, the comparator **refuses** with a clear
message rather than silently comparing different meanings. ``--allow-mismatch``
overrides a specific dimension deliberately.

The unit of comparison is the paired scenario, not a global mean. A **hard-gate
regression** — a scenario that passed in *before* and fails in *after* — sets
``regression = True`` and fails the gate.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from pydantic import Field

from arena.schema import RunManifest, RunResult, _Strict, code_label, model_label
from arena.statistics import mean

if TYPE_CHECKING:
    from arena.store import ArenaStore

_DIMENSIONS = ("code", "model", "scenarios", "scorer", "evidence")


class ComparabilityError(ValueError):
    """Raised when runs cannot be compared along the requested axis."""


class ScenarioDelta(_Strict):
    scenario_id: str
    before_passed: bool | None = None
    after_passed: bool | None = None
    status: str  # regressed | improved | unchanged_pass | unchanged_fail | added | removed
    before_latency_ms: float | None = None
    after_latency_ms: float | None = None
    latency_delta_ms: float | None = None


class ComparisonReport(_Strict):
    before_run_id: str
    after_run_id: str
    varying: str
    dimensions_before: dict[str, str]
    dimensions_after: dict[str, str]
    scenarios: list[ScenarioDelta] = Field(default_factory=list)
    regressions: list[str] = Field(default_factory=list)
    improvements: list[str] = Field(default_factory=list)
    win: int = 0
    tie: int = 0
    loss: int = 0
    regression: bool = False
    #: differences that do not block the comparison but may explain its result
    warnings: list[str] = Field(default_factory=list)


def _settings_warnings(before: RunManifest, after: RunManifest) -> list[str]:
    """Profile settings are no dimension of their own, so a difference is only reported."""
    pb, pa = before.profile, after.profile
    names = sorted(k for k in pb.params.keys() | pa.params.keys() if pb.params.get(k) != pa.params.get(k))
    warnings = [f"profile parameters differ: {', '.join(names)}"] if names else []
    if before.config_hash != after.config_hash:
        warnings.append("profile config_overrides differ")
    if before.seed != after.seed:
        warnings.append(f"seeds differ: {before.seed} != {after.seed}")
    return warnings


def comparison_dimensions(m: RunManifest) -> dict[str, str]:
    """The five comparison-identity dimensions of a run (plan §21)."""
    return {
        "code": code_label(m),
        "model": model_label(m.profile),
        "scenarios": m.scenario_set_hash,
        "scorer": m.scorer_hash or "none",
        "evidence": m.evidence_hash or "none",
    }


def _scenario_passed(results: list[RunResult]) -> bool:
    """A scenario passes only if every one of its repeats passed."""
    return bool(results) and all(r.score.passed for r in results)


def _mean_latency(results: list[RunResult]) -> float | None:
    return mean(r.metrics.latency_ms for r in results)


def _group(results: list[RunResult]) -> dict[str, list[RunResult]]:
    grouped: dict[str, list[RunResult]] = {}
    for r in results:
        grouped.setdefault(r.scenario_id, []).append(r)
    return grouped


def _scenario_delta(
    scenario_id: str, before: list[RunResult] | None, after: list[RunResult] | None
) -> ScenarioDelta:
    """Pair one scenario's repeats of both runs; None means the run does not have it."""
    before_passed = _scenario_passed(before) if before is not None else None
    after_passed = _scenario_passed(after) if after is not None else None
    before_latency = _mean_latency(before) if before else None
    after_latency = _mean_latency(after) if after else None

    if before is None:
        status = "added"
    elif after is None:
        status = "removed"
    elif before_passed and not after_passed:
        status = "regressed"
    elif after_passed and not before_passed:
        status = "improved"
    else:
        status = "unchanged_pass" if before_passed else "unchanged_fail"

    return ScenarioDelta(
        scenario_id=scenario_id,
        before_passed=before_passed,
        after_passed=after_passed,
        status=status,
        before_latency_ms=before_latency,
        after_latency_ms=after_latency,
        latency_delta_ms=(
            after_latency - before_latency if after_latency is not None and before_latency is not None else None
        ),
    )


def compare_runs(
    before_manifest: RunManifest,
    before_results: list[RunResult],
    after_manifest: RunManifest,
    after_results: list[RunResult],
    *,
    varying: str = "code",
    allow_mismatch: set[str] | None = None,
) -> ComparisonReport:
    """Compare two runs, refusing incomparable ones unless overridden."""
    if varying not in _DIMENSIONS:
        raise ValueError(f"varying must be one of {_DIMENSIONS}, got {varying!r}")
    allow_mismatch = allow_mismatch or set()

    dims_b = comparison_dimensions(before_manifest)
    dims_a = comparison_dimensions(after_manifest)

    required_equal = [d for d in _DIMENSIONS if d != varying]
    mismatches = [
        d for d in required_equal if dims_b[d] != dims_a[d] and d not in allow_mismatch
    ]
    if mismatches:
        detail = "; ".join(f"{d}: {dims_b[d]!r} != {dims_a[d]!r}" for d in mismatches)
        raise ComparabilityError(
            f"cannot run a '{varying}' comparison: these dimensions differ but must match: {detail}. "
            f"Pass allow_mismatch={{{', '.join(repr(m) for m in mismatches)}}} to override."
        )

    before_by = _group(before_results)
    after_by = _group(after_results)
    deltas = [
        _scenario_delta(sid, before_by.get(sid), after_by.get(sid))
        for sid in sorted(set(before_by) | set(after_by))
    ]
    regressions = [d.scenario_id for d in deltas if d.status == "regressed"]
    improvements = [d.scenario_id for d in deltas if d.status == "improved"]
    tie = sum(d.status in ("unchanged_pass", "unchanged_fail") for d in deltas)

    return ComparisonReport(
        before_run_id=before_manifest.run_id,
        after_run_id=after_manifest.run_id,
        varying=varying,
        dimensions_before=dims_b,
        dimensions_after=dims_a,
        scenarios=deltas,
        regressions=regressions,
        improvements=improvements,
        win=len(improvements),
        tie=tie,
        loss=len(regressions),
        regression=bool(regressions),
        warnings=_settings_warnings(before_manifest, after_manifest),
    )


def compare_stored_runs(
    store: ArenaStore,
    before_id: str,
    after_id: str,
    *,
    varying: str = "code",
    allow_mismatch: set[str] | None = None,
) -> ComparisonReport:
    """:func:`compare_runs` over two runs read from *store*."""
    return compare_runs(
        *store.read_run(before_id),
        *store.read_run(after_id),
        varying=varying,
        allow_mismatch=allow_mismatch,
    )
