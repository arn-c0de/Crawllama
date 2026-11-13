"""LLM-judged A/B comparison of two stored runs (answer quality).

``arena compare`` answers "did a hard gate flip?". This module answers "did the
*answers* get better or worse?" for runs of the ``answers`` suite: for every
scenario present in both runs it asks the judge

* a **blind pairwise** preference (A/B and B/A order; a disagreement between the
  two orders is reported as ``unsure`` rather than a winner), and
* a **pointwise** 0..1 score for each answer (against the scenario's reference
  answer when one is given),

then aggregates win/tie/loss for the *after* run plus the mean pointwise delta
with a paired bootstrap CI. Judging works on stored runs only, so the agent
model (Ollama) and the judge model (e.g. B1G) never need the GPU at once.

Gate: ``regression`` is set when the after run loses at least ``min_margin``
more pairwise comparisons than it wins, or the CI of the pointwise delta lies
entirely below zero. The margin (default 2) absorbs single flips on live-web
scenarios; an A/A run showed one such flip with nothing changed.
"""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from arena.schema import RunManifest, RunResult
from arena.scoring.judge import JUDGE_PROMPT_VERSION, Judge
from arena.statistics import ci_excludes_zero, paired_bootstrap_ci

Verdict = Literal["after_better", "before_better", "tie", "unsure", "failed"]


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class JudgedScenario(_Strict):
    scenario_id: str
    repeat_index: int
    query: str
    verdict: Verdict
    rationale_ab: str = ""
    rationale_ba: str = ""
    score_before: float | None = None
    score_after: float | None = None
    keyword_recall_before: float | None = None
    keyword_recall_after: float | None = None
    complexity_before: str | None = None
    complexity_after: str | None = None
    latency_before_ms: float = 0.0
    latency_after_ms: float = 0.0


class JudgeReport(_Strict):
    before_run_id: str
    after_run_id: str
    judge_model: str
    judge_prompt_version: str
    model_before: str
    model_after: str
    code_before: str
    code_after: str
    warnings: list[str] = Field(default_factory=list)
    scenarios: list[JudgedScenario] = Field(default_factory=list)
    win: int = 0
    tie: int = 0
    loss: int = 0
    unsure: int = 0
    failed: int = 0
    mean_score_before: float | None = None
    mean_score_after: float | None = None
    score_delta_ci: tuple[float, float] | None = None
    score_delta_significant: bool = False
    regression: bool = False


def _mean(xs: list[float]) -> float | None:
    return sum(xs) / len(xs) if xs else None


def _key(r: RunResult) -> tuple[str, int]:
    return (r.scenario_id, r.repeat_index)


def _code(m: RunManifest) -> str:
    return m.git_sha[:12] + ("+dirty" if m.git_dirty else "")


def _pair_warnings(before: list[RunResult], after: list[RunResult]) -> list[str]:
    def hashes(rs: list[RunResult]) -> set[str]:
        return {str(r.structured_output.get("effective_config_hash")) for r in rs
                if r.structured_output.get("effective_config_hash")}

    warnings = []
    hb, ha = hashes(before), hashes(after)
    if hb and ha and hb != ha:
        warnings.append(
            "effective agent config differs between runs (config.json or profile params changed) "
            "- differences may not be caused by the code/model change alone"
        )
    return warnings


def judge_runs(
    before_manifest: RunManifest,
    before_results: list[RunResult],
    after_manifest: RunManifest,
    after_results: list[RunResult],
    judge: Judge,
    *,
    pointwise: bool = True,
    seed: int = 0,
    min_margin: int = 2,
) -> JudgeReport:
    """Judge every scenario/repeat present in both runs that carries a query."""
    after_by = {_key(r): r for r in after_results}
    report = JudgeReport(
        before_run_id=before_manifest.run_id,
        after_run_id=after_manifest.run_id,
        judge_model=judge.model,
        judge_prompt_version=judge.prompt_version,
        model_before=f"{before_manifest.profile.provider}:{before_manifest.profile.model}",
        model_after=f"{after_manifest.profile.provider}:{after_manifest.profile.model}",
        code_before=_code(before_manifest),
        code_after=_code(after_manifest),
        warnings=_pair_warnings(before_results, after_results),
    )
    if before_manifest.scenario_set_hash != after_manifest.scenario_set_hash:
        report.warnings.append("scenario sets differ - only scenarios present in both runs are judged")

    deltas: list[float] = []
    for b in sorted(before_results, key=_key):
        a = after_by.get(_key(b))
        query = str(b.structured_output.get("query") or "")
        if a is None or not query:
            continue
        reference = b.structured_output.get("reference")
        js = JudgedScenario(
            scenario_id=b.scenario_id,
            repeat_index=b.repeat_index,
            query=query,
            verdict="failed",
            keyword_recall_before=b.metrics.extra.get("keyword_recall"),
            keyword_recall_after=a.metrics.extra.get("keyword_recall"),
            complexity_before=b.metrics.final_complexity,
            complexity_after=a.metrics.final_complexity,
            latency_before_ms=b.metrics.latency_ms,
            latency_after_ms=a.metrics.latency_ms,
        )

        blind = judge.pairwise_blind(query, b.raw_output, a.raw_output)  # A=before, B=after
        js.rationale_ab = blind.order_ab.rationale
        js.rationale_ba = blind.order_ba.rationale
        if blind.failed:
            js.verdict = "failed"
        elif blind.positional_disagreement:
            js.verdict = "unsure"
        else:
            js.verdict = {"A": "before_better", "B": "after_better", "tie": "tie"}[blind.winner]

        if pointwise:
            pb = judge.pointwise(query, b.raw_output, reference)
            pa = judge.pointwise(query, a.raw_output, reference)
            js.score_before = None if pb.failed else pb.score
            js.score_after = None if pa.failed else pa.score
            if js.score_before is not None and js.score_after is not None:
                deltas.append(js.score_after - js.score_before)

        report.scenarios.append(js)

    counts = {"after_better": 0, "before_better": 0, "tie": 0, "unsure": 0, "failed": 0}
    for js in report.scenarios:
        counts[js.verdict] += 1
    report.win = counts["after_better"]
    report.loss = counts["before_better"]
    report.tie = counts["tie"]
    report.unsure = counts["unsure"]
    report.failed = counts["failed"]

    report.mean_score_before = _mean([s.score_before for s in report.scenarios if s.score_before is not None])
    report.mean_score_after = _mean([s.score_after for s in report.scenarios if s.score_after is not None])
    if deltas:
        ci = paired_bootstrap_ci(deltas, seed=seed)
        report.score_delta_ci = ci
        report.score_delta_significant = ci_excludes_zero(ci)
        ci_regressed = ci[1] < 0
    else:
        ci_regressed = False
    report.regression = (report.loss - report.win) >= min_margin or ci_regressed
    return report


# --------------------------------------------------------------------------- #
# Rendering                                                                    #
# --------------------------------------------------------------------------- #
_ICON = {"after_better": "B>A", "before_better": "A>B", "tie": "=", "unsure": "?", "failed": "ERR"}


def _f(x: float | None, fmt: str = "{:.2f}") -> str:
    return "-" if x is None else fmt.format(x)


def to_markdown(report: JudgeReport) -> str:
    lines = [
        f"# Answer A/B: {report.before_run_id} (A) vs {report.after_run_id} (B)",
        "",
        f"- A: `{report.model_before}` @ `{report.code_before}`",
        f"- B: `{report.model_after}` @ `{report.code_after}`",
        f"- judge: `{report.judge_model}` prompt `{report.judge_prompt_version}`",
        "",
        f"**B vs A:** {report.win} win / {report.tie} tie / {report.loss} loss"
        f"  ({report.unsure} unsure, {report.failed} judge failures)",
        f"**Pointwise mean:** A {_f(report.mean_score_before)} -> B {_f(report.mean_score_after)}"
        + (f"  (delta CI95 [{report.score_delta_ci[0]:+.2f}, {report.score_delta_ci[1]:+.2f}]"
           f"{', significant' if report.score_delta_significant else ''})" if report.score_delta_ci else ""),
        f"**Verdict:** {'REGRESSION' if report.regression else 'no regression'}",
    ]
    for w in report.warnings:
        lines.append(f"\n> WARNING: {w}")
    lines += [
        "",
        "| scenario | verdict | score A | score B | kw A | kw B | route A | route B | s A | s B |",
        "|---|---|---|---|---|---|---|---|---|---|",
    ]
    for s in report.scenarios:
        lines.append(
            f"| {s.scenario_id} | {_ICON[s.verdict]} | {_f(s.score_before)} | {_f(s.score_after)} "
            f"| {_f(s.keyword_recall_before)} | {_f(s.keyword_recall_after)} "
            f"| {s.complexity_before or '-'} | {s.complexity_after or '-'} "
            f"| {s.latency_before_ms / 1000:.0f} | {s.latency_after_ms / 1000:.0f} |"
        )
    losers = [s for s in report.scenarios if s.verdict == "before_better"]
    if losers:
        lines += ["", "## Where B got worse"]
        for s in losers:
            lines.append(f"- **{s.scenario_id}**: {s.rationale_ab or s.rationale_ba}")
    return "\n".join(lines) + "\n"


def to_json(report: JudgeReport, *, indent: int = 2) -> str:
    return report.model_dump_json(indent=indent)


__all__ = ["JUDGE_PROMPT_VERSION", "JudgeReport", "JudgedScenario", "judge_runs", "to_json", "to_markdown"]
