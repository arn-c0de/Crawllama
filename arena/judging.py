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
more scenarios than it wins, or the CI of the pointwise delta lies entirely
below zero. The margin (default 2) absorbs single flips on live-web scenarios;
an A/A run showed one such flip with nothing changed. The scenario is the unit
in both checks: its repeats are averaged, so they cannot trip the gate alone.
"""

from __future__ import annotations

import re
from collections import Counter
from collections.abc import Iterable
from typing import Literal

from pydantic import Field

from arena.collectors.latency import llm_duration_ns
from arena.redact import EMAIL_RE, redact_keys
from arena.schema import RunManifest, RunResult, _Strict, code_label, model_label
from arena.scoring.judge import JUDGE_PROMPT_VERSION, Judge, PointwiseResult
from arena.statistics import ci_excludes_zero, mean, paired_bootstrap_ci

Verdict = Literal["after_better", "before_better", "tie", "unsure", "failed"]


class JudgedScenario(_Strict):
    scenario_id: str
    repeat_index: int
    query: str
    verdict: Verdict
    category: str = "misc"
    rationale_ab: str = ""
    rationale_ba: str = ""
    score_before: float | None = None
    score_after: float | None = None
    rationale_before: str = ""
    rationale_after: str = ""
    criteria_before: dict[str, float] = Field(default_factory=dict)
    criteria_after: dict[str, float] = Field(default_factory=dict)
    hallucination_before: bool = False
    hallucination_after: bool = False
    tools_before: list[str] | None = None
    tools_after: list[str] | None = None
    gates_passed_before: bool | None = None
    gates_passed_after: bool | None = None
    llm_calls_before: int | None = None
    llm_calls_after: int | None = None
    tokens_out_before: int | None = None
    tokens_out_after: int | None = None
    llm_s_after: float | None = None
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
    #: per-category rollup: {category: {n, win, tie, loss, mean_before, mean_after}}
    categories: dict[str, dict[str, float | int | None]] = Field(default_factory=dict)
    judge_stats: dict[str, float] = Field(default_factory=dict)


#: blind pairwise winner label (A = before, B = after) -> verdict
_VERDICT_BY_WINNER: dict[str, Verdict] = {"A": "before_better", "B": "after_better", "tie": "tie"}
#: without a baseline, answers scoring below this are listed as the weakest
_WEAK_SCORE = 0.6
#: below this many scenarios a bootstrap CI excludes zero too easily (always, for
#: a single one), so it is reported but neither called significant nor gated on
MIN_CI_SCENARIOS = 5


def _key(r: RunResult) -> tuple[str, int]:
    return (r.scenario_id, r.repeat_index)


def _code(m: RunManifest) -> str:
    return code_label(m, 12)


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


_INTL_PHONE = re.compile(r"(?<![\w+])\+\d[\d\s().-]{7,}\d(?!\w)")


def redact_for_judge(text: str | None) -> str | None:
    """Mask what must not leave the machine before an answer goes to a cloud judge.

    Emails, international phone numbers and secret tokens are masked; IPs and
    plain numbers stay, because IP lookups and numeric answers are graded on them.
    """
    if text is None:
        return None
    text = EMAIL_RE.sub("[REDACTED_EMAIL]", text)
    text = _INTL_PHONE.sub("[REDACTED_PHONE]", text)
    return redact_keys(text)


def scenario_categories() -> dict[str, str]:
    """scenario id -> category from the checked-in cases ("misc" if unknown)."""
    try:
        from arena.loader import load_all_scenarios

        return {sid: sc.category for sid, sc in load_all_scenarios().items()}
    except Exception:  # noqa: BLE001 - a broken case file must not stop judging
        return {}


def _trace(r: RunResult) -> list[str] | None:
    t = r.structured_output.get("tool_trace")
    return [str(x) for x in t] if isinstance(t, list) else None


def _usage(r: RunResult | None) -> tuple[int | None, int | None, float | None]:
    """(llm calls, output tokens, seconds spent in LLM calls) from a result's events."""
    if r is None or not r.events:
        return None, None, None
    from arena.collectors import collect_usage

    u = collect_usage(r.events)
    secs = llm_duration_ns(r.events) / 1e9
    return u.llm_calls, (u.tokens_out if u.token_source else None), round(secs, 1)


def _answered(r: RunResult) -> bool:
    """False for a crashed scenario or one that produced no answer text."""
    return r.metrics.success is not False and bool((r.raw_output or "").strip())


def _scenario_details(b: RunResult | None, a: RunResult, query: str, category: str) -> JudgedScenario:
    js = JudgedScenario(
        scenario_id=a.scenario_id,
        repeat_index=a.repeat_index,
        query=query,
        category=category,
        verdict="failed",
        keyword_recall_before=b.metrics.extra.get("keyword_recall") if b else None,
        keyword_recall_after=a.metrics.extra.get("keyword_recall"),
        complexity_before=b.metrics.final_complexity if b else None,
        complexity_after=a.metrics.final_complexity,
        latency_before_ms=b.metrics.latency_ms if b else 0.0,
        latency_after_ms=a.metrics.latency_ms,
        tools_before=_trace(b) if b else None,
        tools_after=_trace(a),
        gates_passed_before=b.score.passed if b else None,
        gates_passed_after=a.score.passed,
    )
    js.llm_calls_before, js.tokens_out_before, _ = _usage(b)
    js.llm_calls_after, js.tokens_out_after, js.llm_s_after = _usage(a)
    return js


def _compare_answers(
    judge: Judge, js: JudgedScenario, query: str, before: str | None, after: str, reference: str | None,
) -> Verdict:
    """None means no baseline. An empty answer loses against any usable answer."""
    if before is None or (not before and not after):
        return "tie"
    if not before:
        return "after_better"
    if not after:
        return "before_better"
    if before == after:  # nothing to prefer, so do not pay for two judge calls
        js.rationale_ab = "identical answers"
        return "tie"

    blind = judge.pairwise_blind(query, before, after, reference)
    js.rationale_ab = blind.order_ab.rationale
    js.rationale_ba = blind.order_ba.rationale
    if blind.failed:
        return "failed"
    if blind.positional_disagreement:
        return "unsure"
    return _VERDICT_BY_WINNER[blind.winner]


def _grade_answer(
    judge: Judge, query: str, answer: str, reference: str | None, tools: list[str] | None,
) -> PointwiseResult:
    """Count a missing answer as zero and leave an unsuccessful judge call unscored."""
    if not answer:
        return PointwiseResult(failed=False, score=0.0)
    grade = judge.pointwise(query, answer, reference, tool_trace=tools)
    return PointwiseResult(failed=True) if grade.failed else grade


def _judge_one(
    b: RunResult | None,
    a: RunResult,
    judge: Judge,
    *,
    category: str,
    pointwise: bool,
    redact: bool,
) -> JudgedScenario:
    """Pairwise (when a baseline result exists) + pointwise for one scenario."""
    red = redact_for_judge if redact else (lambda x: x)
    query = str(a.structured_output.get("query") or (b.structured_output.get("query") if b else "") or "")
    history = a.structured_output.get("history")
    shown_query = red(f"{history}\n\nFinal question:\n{query}" if history else query) or ""
    reference = red(a.structured_output.get("reference") or (b.structured_output.get("reference") if b else None))
    js = _scenario_details(b, a, query, category)
    after = (red(a.raw_output) or "") if _answered(a) else ""
    before = None
    if b is not None:
        before = (red(b.raw_output) or "") if _answered(b) else ""
    js.verdict = _compare_answers(judge, js, shown_query, before, after, reference)

    if pointwise:
        grade = _grade_answer(judge, shown_query, after, reference, js.tools_after)
        js.score_after, js.rationale_after = grade.score, grade.rationale
        js.criteria_after, js.hallucination_after = grade.criteria, grade.hallucination
        if before is not None:
            # same answer and tools means the same prompt: reuse the grade
            if before != after or js.tools_before != js.tools_after:
                grade = _grade_answer(judge, shown_query, before, reference, js.tools_before)
            js.score_before, js.rationale_before = grade.score, grade.rationale
            js.criteria_before, js.hallucination_before = grade.criteria, grade.hallucination
    if not after:
        js.rationale_after = "no answer (scenario failed or returned nothing)"
    return js


def judge_runs(
    before_manifest: RunManifest | None,
    before_results: list[RunResult] | None,
    after_manifest: RunManifest,
    after_results: list[RunResult],
    judge: Judge,
    *,
    pointwise: bool = True,
    seed: int = 0,
    min_margin: int = 2,
    workers: int = 1,
    redact: bool = False,
    categories: dict[str, str] | None = None,
    volatile: set[str] | None = None,
) -> JudgeReport:
    """Judge every scenario/repeat of the *after* run that carries a query.

    With a baseline (*before*) run, each scenario present in both gets a blind
    pairwise verdict plus pointwise grades of both answers. Without one, only
    the after answers are graded (first run of a new baseline).

    *volatile* scenario ids (live-web facts that change over time) count in the
    pairwise tally but are left out of the pointwise delta and its CI.
    """
    from concurrent.futures import ThreadPoolExecutor

    cats = categories if categories is not None else scenario_categories()
    volatile = volatile or set()
    before_results = before_results or []
    before_by = {_key(r): r for r in before_results}
    report = JudgeReport(
        before_run_id=before_manifest.run_id if before_manifest else "",
        after_run_id=after_manifest.run_id,
        judge_model=judge.model,
        judge_prompt_version=judge.prompt_version,
        model_before=model_label(before_manifest.profile) if before_manifest else "-",
        model_after=model_label(after_manifest.profile),
        code_before=_code(before_manifest) if before_manifest else "-",
        code_after=_code(after_manifest),
        warnings=_pair_warnings(before_results, after_results) if before_manifest else [],
    )
    if before_manifest and before_manifest.scenario_set_hash != after_manifest.scenario_set_hash:
        report.warnings.append("scenario sets differ - only scenarios present in both runs are compared")

    jobs = []
    changed: set[str] = set()
    for a in sorted(after_results, key=_key):
        if not str(a.structured_output.get("query") or ""):
            continue
        b = before_by.get(_key(a))
        if before_manifest is not None and b is None:
            continue
        if b is not None and b.structured_output.get("query") != a.structured_output["query"]:
            changed.add(a.scenario_id)  # the old answer belongs to another question
            continue
        jobs.append((b, a))

    if changed:
        report.warnings.append("question changed since the baseline, not compared: " + ", ".join(sorted(changed)))

    def run(job: tuple[RunResult | None, RunResult]) -> JudgedScenario:
        b, a = job
        return _judge_one(b, a, judge, category=cats.get(a.scenario_id, "misc"),
                          pointwise=pointwise, redact=redact)

    if workers > 1 and len(jobs) > 1:
        with ThreadPoolExecutor(max_workers=workers) as pool:
            report.scenarios = list(pool.map(run, jobs))
    else:
        report.scenarios = [run(j) for j in jobs]

    _aggregate(report, seed=seed, min_margin=min_margin, has_baseline=before_manifest is not None,
               volatile=volatile)
    return report


def _aggregate(report: JudgeReport, *, seed: int, min_margin: int, has_baseline: bool,
               volatile: set[str]) -> None:
    counts = Counter(js.verdict for js in report.scenarios)
    if has_baseline:
        report.win = counts["after_better"]
        report.loss = counts["before_better"]
        report.tie = counts["tie"]
        report.unsure = counts["unsure"]
        report.failed = counts["failed"]

    stable = [s for s in report.scenarios if s.scenario_id not in volatile]
    scored = _scored(stable, has_baseline=has_baseline)
    report.mean_score_before = _mean_of(scored, "score_before")
    report.mean_score_after = _mean_of(scored, "score_after")
    deltas = _per_scenario(
        (s.scenario_id, s.score_after - s.score_before) for s in scored
        if s.score_after is not None and s.score_before is not None
    )
    ci_regressed = False
    if deltas:
        ci = paired_bootstrap_ci(deltas, seed=seed)
        report.score_delta_ci = ci
        report.score_delta_significant = len(deltas) >= MIN_CI_SCENARIOS and ci_excludes_zero(ci)
        ci_regressed = report.score_delta_significant and ci[1] < 0
    net_lost = sum(_per_scenario((s.scenario_id, _LOSS_POINTS.get(s.verdict, 0.0)) for s in report.scenarios))
    report.regression = has_baseline and (net_lost >= min_margin - 1e-9 or ci_regressed)

    by_cat: dict[str, list[JudgedScenario]] = {}
    for s in report.scenarios:
        by_cat.setdefault(s.category, []).append(s)
    for cat, items in sorted(by_cat.items()):
        report.categories[cat] = _category_rollup(items, has_baseline=has_baseline, volatile=volatile)


#: contribution of one verdict to the net number of lost scenarios
_LOSS_POINTS: dict[str, float] = {"before_better": 1.0, "after_better": -1.0}


def _per_scenario(values: Iterable[tuple[str, float]]) -> list[float]:
    """Mean value of each scenario over its repeats, in first-seen order."""
    grouped: dict[str, list[float]] = {}
    for scenario_id, value in values:
        grouped.setdefault(scenario_id, []).append(value)
    return [sum(v) / len(v) for v in grouped.values()]


def _scored(items: list[JudgedScenario], *, has_baseline: bool) -> list[JudgedScenario]:
    """Rows the score means are taken over.

    With a baseline only rows graded on both sides count; otherwise a failed
    judge call on one side would shift one mean and look like a change.
    """
    if not has_baseline:
        return items
    return [s for s in items if s.score_before is not None and s.score_after is not None]


def _mean_of(items: list[JudgedScenario], attr: str) -> float | None:
    """Mean of a numeric field over the scenarios that have it."""
    return mean(float(v) for s in items if (v := getattr(s, attr)) is not None)


def _category_rollup(
    items: list[JudgedScenario], *, has_baseline: bool, volatile: set[str]
) -> dict[str, float | int | None]:
    verdicts = Counter(s.verdict for s in items) if has_baseline else Counter()
    stable = _scored([s for s in items if s.scenario_id not in volatile], has_baseline=has_baseline)
    return {
        "n": len(items),
        "win": verdicts["after_better"],
        "tie": verdicts["tie"],
        "loss": verdicts["before_better"],
        "mean_before": _mean_of(stable, "score_before"),
        "mean_after": _mean_of(stable, "score_after"),
        "gate_fail_after": sum(s.gates_passed_after is False for s in items),
        "latency_after_s": mean(s.latency_after_ms / 1000 for s in items),
        "latency_before_s": mean(s.latency_before_ms / 1000 for s in items) if has_baseline else None,
        "llm_calls_after": _mean_of(items, "llm_calls_after"),
        "llm_calls_before": _mean_of(items, "llm_calls_before"),
    }


# --------------------------------------------------------------------------- #
# Rendering                                                                    #
# --------------------------------------------------------------------------- #
_ICON = {"after_better": "B>A", "before_better": "A>B", "tie": "=", "unsure": "?", "failed": "ERR"}


def _f(x: float | None, fmt: str = "{:.2f}") -> str:
    return "-" if x is None else fmt.format(x)


def _cut(text: str, n: int = 600) -> str:
    text = " ".join((text or "").split())
    return text if len(text) <= n else text[:n] + " …"


def _tools(t: list[str] | None) -> str:
    return "-" if t is None else (", ".join(t) or "none")


def _crit(c: dict[str, float]) -> str:
    return " ".join(f"{k[:4]}={v:.1f}" for k, v in c.items()) or "-"


def _judge_stats_text(stats: dict[str, float]) -> str:
    """``7 calls, 2 cached, $0.12`` (the cost only when the backend reported one)."""
    return (f"{int(stats.get('calls', 0))} calls, {int(stats.get('cached', 0))} cached"
            + (f", ${stats['cost_usd']:.2f}" if stats.get("cost_usd") else ""))


def newly_failing(report: JudgeReport) -> list[str]:
    """Scenarios whose hard gates passed in the baseline and fail now.

    Shown for information: the judge verdicts decide about a regression.
    """
    return sorted({s.scenario_id for s in report.scenarios
                   if s.gates_passed_before and s.gates_passed_after is False})


def _header_lines(report: JudgeReport, has_base: bool) -> list[str]:
    lines = [
        (f"# Answer eval: {report.before_run_id} (A, baseline) vs {report.after_run_id} (B)"
         if has_base else f"# Answer eval: {report.after_run_id} (no baseline - pointwise only)"),
        "",
    ]
    if has_base:
        lines.append(f"- A: `{report.model_before}` @ `{report.code_before}`")
    lines += [
        f"- B: `{report.model_after}` @ `{report.code_after}`",
        f"- judge: `{report.judge_model}` prompt `{report.judge_prompt_version}`"
        + (f" - {_judge_stats_text(report.judge_stats)}" if report.judge_stats else ""),
        "",
    ]
    if has_base:
        lines += [
            f"**B vs A:** {report.win} win / {report.tie} tie / {report.loss} loss"
            f"  ({report.unsure} unsure, {report.failed} judge failures)",
            f"**Score:** A {_f(report.mean_score_before)} -> B {_f(report.mean_score_after)}"
            + (f"  (delta CI95 [{report.score_delta_ci[0]:+.2f}, {report.score_delta_ci[1]:+.2f}]"
               f"{', significant' if report.score_delta_significant else ', not significant'})"
               if report.score_delta_ci else ""),
            f"**Verdict:** {'REGRESSION' if report.regression else 'no regression'}",
        ]
        if flipped := newly_failing(report):
            lines.append(f"**Hard gates newly failing:** {', '.join(flipped)}")
    else:
        lines.append(f"**Score:** {_f(report.mean_score_after)}")
    lines += [f"\n> WARNING: {w}" for w in report.warnings]
    return lines


def _area_table(report: JudgeReport, has_base: bool) -> list[str]:
    lines = ["", "## By area", "",
             "| area | n | W/T/L | score A | score B | delta | gate fails B | s A | s B | LLM calls A | LLM calls B |",
             "|---|---|---|---|---|---|---|---|---|---|---|"]
    for cat, c in report.categories.items():
        mb, ma = c.get("mean_before"), c.get("mean_after")
        delta = f"{ma - mb:+.2f}" if (mb is not None and ma is not None) else "-"
        wtl = f"{c['win']}/{c['tie']}/{c['loss']}" if has_base else "-"
        lines.append(f"| {cat} | {c['n']} | {wtl} | {_f(mb)} | {_f(ma)} | {delta} "
                     f"| {c.get('gate_fail_after', 0)} | {_f(c.get('latency_before_s'), '{:.0f}')} "
                     f"| {_f(c.get('latency_after_s'), '{:.0f}')} | {_f(c.get('llm_calls_before'), '{:.1f}')} "
                     f"| {_f(c.get('llm_calls_after'), '{:.1f}')} |")
    return lines


def _detail_section(
    title: str,
    items: list[JudgedScenario],
    answers_before: dict[tuple[str, int], str] | None,
    answers_after: dict[tuple[str, int], str] | None,
) -> list[str]:
    """One ``##`` section with a block per scenario; nothing when *items* is empty."""
    if not items:
        return []
    lines = ["", f"## {title}"]
    for s in items:
        k = (s.scenario_id, s.repeat_index)
        lines += [
            "",
            f"### {s.scenario_id}  ({s.category})",
            f"- question: {_cut(s.query, 200)}",
            f"- score A {_f(s.score_before)} -> B {_f(s.score_after)};"
            f" criteria B: {_crit(s.criteria_after)}"
            + ("; **B hallucinated**" if s.hallucination_after else ""),
            f"- tools A: {_tools(s.tools_before)} | tools B: {_tools(s.tools_after)}",
            f"- judge: {s.rationale_ab or s.rationale_ba or s.rationale_after}",
        ]
        if answers_before and k in answers_before:
            lines.append(f"- A said: {_cut(answers_before[k])}")
        if answers_after and k in answers_after:
            lines.append(f"- B said: {_cut(answers_after[k])}")
    return lines


def _scenario_table(report: JudgeReport, has_base: bool) -> list[str]:
    lines = ["", "## All scenarios", "",
             "| scenario | area | verdict | score A | score B | kw B | gates B | tools B | s A | s B | LLM B (calls/tok/s) |",
             "|---|---|---|---|---|---|---|---|---|---|---|"]
    for s in report.scenarios:
        gates = "-" if s.gates_passed_after is None else ("ok" if s.gates_passed_after else "FAIL")
        lines.append(
            f"| {s.scenario_id} | {s.category} | {_ICON[s.verdict] if has_base else '-'} "
            f"| {_f(s.score_before)} | {_f(s.score_after)} | {_f(s.keyword_recall_after)} | {gates} "
            f"| {_tools(s.tools_after)} | {s.latency_before_ms / 1000:.0f} | {s.latency_after_ms / 1000:.0f} "
            f"| {s.llm_calls_after if s.llm_calls_after is not None else '-'}/"
            f"{s.tokens_out_after if s.tokens_out_after is not None else '-'}/"
            f"{_f(s.llm_s_after, '{:.0f}')} |"
        )
    return lines


def to_markdown(
    report: JudgeReport,
    answers_before: dict[tuple[str, int], str] | None = None,
    answers_after: dict[tuple[str, int], str] | None = None,
) -> str:
    """Human report. Pass the raw answers to include excerpts for changed scenarios."""
    has_base = bool(report.before_run_id)
    lines = _header_lines(report, has_base) + _area_table(report, has_base)
    if has_base:
        details = [("Got worse", [s for s in report.scenarios if s.verdict == "before_better"]),
                   ("Got better", [s for s in report.scenarios if s.verdict == "after_better"])]
    else:
        details = [(f"Weakest answers (score < {_WEAK_SCORE})",
                    sorted([s for s in report.scenarios if s.score_after is not None and s.score_after < _WEAK_SCORE],
                           key=lambda s: s.score_after or 0))]
    for title, items in details:
        lines += _detail_section(title, items, answers_before, answers_after)
    lines += _scenario_table(report, has_base)
    return "\n".join(lines) + "\n"


def to_json(report: JudgeReport, *, indent: int = 2) -> str:
    # Not arena.schema.dump_json: stored judgements keep non-ASCII unescaped.
    return report.model_dump_json(indent=indent)


__all__ = ["JUDGE_PROMPT_VERSION", "JudgeReport", "JudgedScenario", "judge_runs", "to_json", "to_markdown"]
