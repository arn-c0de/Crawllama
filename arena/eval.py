"""Autonomous answer evaluation: run -> compare with baseline -> frontier judge -> report.

``arena eval`` is the one command to run after any change (code, prompt,
config, Ollama model)::

    run the suite with the profile's real model (live_agent / live_session / live_api)
      -> look up the baseline run for (suite, profile id)
      -> judge every answer against the baseline answer (blind pairwise + rubric v3)
      -> write report.md / report.json under data/arena/judgements/
      -> optionally promote the new run to baseline (only full runs without regression)

Baselines live in ``data/arena/baselines.json``::

    {"answers-full": {"ollama-qwen3-4b": "<run_id>", ...}, ...}

The agent run and the judging are separate steps, so the local Ollama model and
a cloud judge never compete, and a stored run can be judged again later
(``arena judge``) with another judge or rubric.
"""

from __future__ import annotations

import json
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path

from arena.judging import JudgeReport, _answered, _f, _judge_stats_text, judge_runs, newly_failing, to_json, to_markdown
from arena.loader import ScenarioError, resolve_suite, scenario_index
from arena.runner import ArenaRunner, progress_logger
from arena.schema import Profile, RunManifest, RunResult, model_label
from arena.scoring.backends import DEFAULT_JUDGE_URL, JudgeStats, cached_completion, make_judge_completion
from arena.scoring.judge import Judge
from arena.statistics import mean
from arena.store import ArenaStore, secure_mkdir, write_secure

#: judge backends whose requests leave the machine; answers are redacted for them
CLOUD_JUDGES = {"claude-cli", "anthropic"}


# --------------------------------------------------------------------------- #
# Baseline registry                                                            #
# --------------------------------------------------------------------------- #
class BaselineRegistry:
    def __init__(self, store: ArenaStore) -> None:
        self.store = store
        self.path = store.root / "baselines.json"

    def _load(self) -> dict[str, dict[str, str]]:
        if not self.path.exists():
            return {}
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
        except ValueError:
            return {}
        return data if isinstance(data, dict) else {}

    def get(self, suite_id: str, profile_id: str) -> str | None:
        run_id = self._load().get(suite_id, {}).get(profile_id)
        return run_id if run_id and self.store.is_complete(run_id) else None

    def set(self, suite_id: str, profile_id: str, run_id: str) -> None:
        with self.store.mutation():
            self.store.require_complete(run_id)
            data = self._load()
            data.setdefault(suite_id, {})[profile_id] = run_id
            write_secure(self.path, json.dumps(data, indent=2, sort_keys=True))

    def all(self) -> dict[str, dict[str, str]]:
        return self._load()


# --------------------------------------------------------------------------- #
# Pipeline                                                                     #
# --------------------------------------------------------------------------- #
@dataclass
class EvalOptions:
    suite: str = "answers-full"
    judge: str = "claude-cli"
    judge_model: str | None = None
    judge_url: str = DEFAULT_JUDGE_URL
    effort: str | None = None
    areas: set[str] | None = None
    repeats: int | None = None
    baseline: str | None = None
    #: judge an existing run instead of running the suite
    run_id: str | None = None
    promote: bool = False
    min_margin: int = 2
    workers: int = 4
    pointwise: bool = True
    use_cache: bool = True
    seed: int = 0

    @property
    def redact_answers(self) -> bool:
        """True when the judge backend is a cloud service, so answers must be masked first."""
        return self.judge in CLOUD_JUDGES


@dataclass
class EvalOutcome:
    run_id: str
    baseline_id: str | None
    report: JudgeReport
    report_md: Path
    report_json: Path
    promoted: bool = False
    notes: list[str] = field(default_factory=list)
    #: nothing (or too little) was actually judged: the result proves nothing
    inconclusive: bool = False

    @property
    def regression(self) -> bool:
        return self.report.regression


def build_judge(opts: EvalOptions, store: ArenaStore) -> tuple[Judge, JudgeStats]:
    stats = JudgeStats()
    complete, label = make_judge_completion(
        opts.judge, model=opts.judge_model, url=opts.judge_url, effort=opts.effort, stats=stats
    )
    if opts.use_cache:
        complete = cached_completion(complete, store.root / "judge_cache", model=label, stats=stats,
                                     effort=opts.effort)
    return Judge(complete, model=label), stats


def _answers(results: list[RunResult]) -> dict[tuple[str, int], str]:
    return {(r.scenario_id, r.repeat_index): r.raw_output for r in results}


def volatile_scenarios() -> set[str]:
    """Ids of scenarios tagged ``volatile`` (live-web facts that drift over time)."""
    return scenario_index()[1]


def _is_partial(suite_id: str, results: list[RunResult]) -> bool:
    """True if *results* cover only part of the suite (e.g. a run made with ``--area``)."""
    try:
        wanted = {s.id for s in resolve_suite(suite_id)}
    except ScenarioError:
        return False  # suite no longer resolvable: nothing to compare against
    have = {r.scenario_id for r in results}
    # scenarios removed from the suite since the run must not hide missing ones
    return bool(have & wanted) and not wanted <= have


def judgements_dir(store: ArenaStore) -> Path:
    """Where judge reports are stored (created owner-only on first use)."""
    path = store.root / "judgements"
    secure_mkdir(path)
    return path


def _candidate_run(
    profile: Profile, opts: EvalOptions, store: ArenaStore, log: Callable[[str], None]
) -> tuple[RunManifest, list[RunResult]]:
    """Run the suite, or load the existing run named by ``opts.run_id``."""
    if opts.run_id:
        store.require_complete(opts.run_id)
        manifest, results = store.read_run(opts.run_id)
        log(f"judging existing run {opts.run_id}")
        return manifest, results

    log(f"running suite {opts.suite!r} with {model_label(profile)}"
        + (f" (areas: {', '.join(sorted(opts.areas))})" if opts.areas else ""))

    manifest, results, summary = ArenaRunner(store).run_suite(
        opts.suite, profile, seed=opts.seed, categories=opts.areas,
        repeats=opts.repeats, progress=progress_logger(log),
    )
    log(f"run {manifest.run_id}: {summary.passed}/{summary.scenario_count} hard gates passed")
    return manifest, results


def _persist_report(
    store: ArenaStore, report: JudgeReport, stem: str,
    before_results: list[RunResult], after_results: list[RunResult],
) -> tuple[Path, Path]:
    """Write ``<stem>.md`` / ``<stem>.json`` plus ``latest-eval.md``; returns both report paths."""
    md = to_markdown(report, _answers(before_results), _answers(after_results))
    with store.mutation():
        store.require_complete(report.after_run_id)
        if report.before_run_id:
            store.require_complete(report.before_run_id)
        out_dir = judgements_dir(store)
        md_path, json_path = out_dir / f"{stem}.md", out_dir / f"{stem}.json"
        write_secure(md_path, md)
        write_secure(json_path, to_json(report))
        write_secure(store.root / "latest-eval.md", md)
    return md_path, json_path


#: share of scenarios without a usable verdict above which a report proves nothing
_MAX_UNJUDGED_SHARE = 0.2


def unanswered(results: list[RunResult]) -> int:
    """How many questions of a run got no answer (crash, timeout or empty text)."""
    return sum(1 for r in results if r.structured_output.get("query") and not _answered(r))


def _inconclusive(report: JudgeReport, *, pointwise: bool, has_baseline: bool, missing: int = 0) -> str:
    """Reason why *report* cannot back a gate/promotion decision ("" if it can)."""
    total = len(report.scenarios)
    if not total:
        return "no scenario was judged (the run has no answers with a query)"
    if missing > total * _MAX_UNJUDGED_SHARE:
        return f"{missing} of {total} questions got no answer (is the model reachable?)"
    unusable = sum(
        1 for s in report.scenarios
        if (has_baseline and s.verdict == "failed") or (pointwise and s.score_after is None)
    )
    if unusable > total * _MAX_UNJUDGED_SHARE:
        return f"the judge gave no usable verdict for {unusable} of {total} scenarios"
    return ""


def _promote(
    registry: BaselineRegistry, manifest: RunManifest, *,
    requested: bool, partial: bool, regression: bool, has_baseline: bool, notes: list[str],
    inconclusive: str = "",
) -> bool:
    """Make the run the baseline when allowed; the reason goes into *notes*."""
    if inconclusive:
        notes.append(f"not promoted: {inconclusive}")
        return False
    if requested:
        if partial:
            notes.append("not promoted: partial run (--area); promote only full-suite runs")
            return False
        if regression:
            notes.append("not promoted: regression against the baseline")
            return False
        note = f"promoted {manifest.run_id} to baseline"
    elif not has_baseline and not partial:
        note = f"first full run - {manifest.run_id} is now the baseline"
    else:
        return False
    registry.set(manifest.suite_id, manifest.profile.id, manifest.run_id)
    notes.append(note)
    return True


def run_eval(
    profile: Profile,
    opts: EvalOptions,
    store: ArenaStore | None = None,
    *,
    log: Callable[[str], None] = print,
    judge: Judge | None = None,
) -> EvalOutcome:
    store = store or ArenaStore()
    registry = BaselineRegistry(store)
    notes: list[str] = []

    # a mistyped --baseline must fail before the (long) live suite runs
    if opts.baseline and not store.is_complete(opts.baseline):
        raise ValueError(f"baseline run {opts.baseline!r} not found or incomplete")
    # the same goes for a judge that is not installed or configured
    stats = None
    if judge is None:
        judge, stats = build_judge(opts, store)

    after_manifest, after_results = _candidate_run(profile, opts, store, log)

    baseline_id = opts.baseline or registry.get(after_manifest.suite_id, after_manifest.profile.id)
    before_manifest: RunManifest | None = None
    before_results: list[RunResult] | None = None
    if baseline_id == after_manifest.run_id:
        baseline_id = None
    if baseline_id:
        before_manifest, before_results = store.read_run(baseline_id)
        log(f"baseline {baseline_id} ({before_manifest.git_sha[:10]})")
    else:
        notes.append("no baseline yet - answers are graded pointwise only")
        log("no baseline for this suite/profile - pointwise grading only")
    # pairwise needs a baseline; without one, pairwise-only would judge nothing
    pointwise = opts.pointwise or before_manifest is None
    log(f"judging with {opts.judge}:{judge.model} ({opts.workers} workers)")
    categories, volatile = scenario_index()
    report = judge_runs(
        before_manifest, before_results, after_manifest, after_results, judge,
        pointwise=pointwise, seed=opts.seed, min_margin=opts.min_margin,
        workers=opts.workers, redact=opts.redact_answers,
        categories=categories, volatile=volatile,
    )
    if stats is not None:
        report.judge_stats = stats.as_dict()

    md_path, json_path = _persist_report(
        store, report, f"{baseline_id or 'none'}__{after_manifest.run_id}", before_results or [], after_results
    )

    # a run judged via --run may itself have been made with --area
    partial = bool(opts.areas) or _is_partial(after_manifest.suite_id, after_results)
    inconclusive = _inconclusive(report, pointwise=pointwise, has_baseline=baseline_id is not None,
                                 missing=unanswered(after_results))
    if inconclusive:
        notes.append(f"inconclusive: {inconclusive}")
    promoted = _promote(
        registry, after_manifest, requested=opts.promote, partial=partial,
        regression=report.regression, has_baseline=baseline_id is not None, notes=notes,
        inconclusive=inconclusive,
    )

    return EvalOutcome(
        run_id=after_manifest.run_id, baseline_id=baseline_id, report=report,
        report_md=md_path, report_json=json_path, promoted=promoted, notes=notes,
        inconclusive=bool(inconclusive),
    )


def summary_lines(outcome: EvalOutcome) -> list[str]:
    r = outcome.report
    out = [""]
    if outcome.baseline_id:
        out.append(f"B vs baseline: {r.win} win / {r.tie} tie / {r.loss} loss  ({r.unsure} unsure, {r.failed} failed)")
        out.append(f"score {_f(r.mean_score_before)} -> {_f(r.mean_score_after)}" + (
            f"  CI95 [{r.score_delta_ci[0]:+.2f}, {r.score_delta_ci[1]:+.2f}]" if r.score_delta_ci else ""))
        out.append("REGRESSION" if r.regression else "no regression")
        if flipped := newly_failing(r):
            out.append("hard gates newly failing: " + ", ".join(flipped))
    else:
        out.append("score " + _f(r.mean_score_after))
    for cat, c in r.categories.items():
        ma, mb = c.get("mean_after"), c.get("mean_before")
        d = f" ({ma - mb:+.2f})" if ma is not None and mb is not None else ""
        sa, sb = c.get("latency_after_s"), c.get("latency_before_s")
        t = f"  {sa:.0f}s" + (f" (was {sb:.0f}s)" if sb is not None else "") if sa is not None else ""
        out.append(f"  {cat:<18} {_f(ma)}{d}{t}")
    if r.judge_stats:
        out.append(f"judge: {_judge_stats_text(r.judge_stats)}")
    lat_a = mean(s.latency_after_ms for s in r.scenarios)
    lat_b = mean(s.latency_before_ms for s in r.scenarios if s.latency_before_ms)
    if lat_a is not None:
        out.append(f"avg time per question: {lat_a / 1000:.0f}s"
                   + (f" (baseline {lat_b / 1000:.0f}s)" if lat_b is not None else ""))
    out += outcome.notes
    out.append(f"report: {outcome.report_md}")
    return out
