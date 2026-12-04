"""Command-line interface: ``python -m arena ...``.

Milestone A commands::

    arena validate                       # validate all scenarios & suites
    arena drivers                        # list registered drivers
    arena run --suite smoke --profile mock [--seed N] [--no-store] [--json]
    arena list                           # show the run index
    arena show <run_id>                  # show one run's results
    arena doctor                         # report incomplete/partial run dirs
    arena judge --before A --after B     # LLM-judged answer A/B of two stored runs
    arena eval --profile P [--area a,b]  # run live suite -> baseline -> Claude judge -> report
    arena baseline [--set RUN_ID]        # list / set answer baselines
    arena tune --profiles P1,P2          # rank profiles by judge score

Exit codes: ``run`` exits non-zero if any scenario failed (usable as a smoke
gate); ``validate`` exits non-zero on any invalid fixture.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

from arena.drivers import known_drivers
from arena.loader import ScenarioError, validate_all
from arena.runner import ArenaRunner
from arena.schema import Profile
from arena.store import ArenaStore

# Built-in profiles usable by id without a file.
_BUILTIN_PROFILES: dict[str, Profile] = {
    "mock": Profile(id="mock", provider="mock", model="mock"),
}


def _resolve_profile(spec: str) -> Profile:
    if spec in _BUILTIN_PROFILES:
        return _BUILTIN_PROFILES[spec]
    path = Path(spec)
    if path.exists():
        return Profile.model_validate(json.loads(path.read_text(encoding="utf-8")))
    raise SystemExit(f"unknown profile {spec!r} (built-ins: {sorted(_BUILTIN_PROFILES)}; or pass a JSON path)")


def _store(args: argparse.Namespace) -> ArenaStore:
    """The run store under ``--root``, or the default location."""
    return ArenaStore(args.root) if args.root else ArenaStore()


def _log_stderr(message: str) -> None:
    """Progress output for long eval runs; stdout stays free for results."""
    print(message, file=sys.stderr)


def _runs_complete(store: ArenaStore, *run_ids: str) -> bool:
    """True if every run exists and is complete; otherwise report the first gap."""
    for run_id in run_ids:
        if not store.is_complete(run_id):
            print(f"run {run_id!r} not found or incomplete", file=sys.stderr)
            return False
    return True


def _cmd_validate(_args: argparse.Namespace) -> int:
    try:
        cases, suites = validate_all()
    except ScenarioError as exc:
        print(f"INVALID: {exc}", file=sys.stderr)
        return 1
    print(f"OK: {len(cases)} scenarios, {len(suites)} suites")
    for s in suites:
        print(f"  suite: {s}")
    return 0


def _cmd_drivers(_args: argparse.Namespace) -> int:
    for name in known_drivers():
        print(name)
    return 0


def _cmd_run(args: argparse.Namespace) -> int:
    profile = _resolve_profile(args.profile)
    store = _store(args)
    runner = ArenaRunner(store)
    try:
        manifest, results, summary = runner.run_suite(
            args.suite, profile, seed=args.seed, persist=not args.no_store
        )
    except ScenarioError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2

    if args.json:
        print(json.dumps(summary.model_dump(), indent=2))
    else:
        _print_table(manifest.run_id, results)
        status = "PASS" if summary.failed == 0 else "FAIL"
        print(
            f"\n{status}  run={manifest.run_id}  suite={summary.suite_id}  "
            f"profile={summary.profile_id}  {summary.passed}/{summary.scenario_count} passed  "
            f"mean_latency={summary.mean_latency_ms:.1f}ms"
        )
        if not args.no_store:
            print(f"stored: {store.runs_dir / manifest.run_id}")
    return 0 if summary.failed == 0 else 1


def _print_table(run_id: str, results: list[Any]) -> None:
    width = max((len(r.scenario_id) for r in results), default=10)
    for r in results:
        mark = "PASS" if r.score.passed else "FAIL"
        line = f"  [{mark}] {r.scenario_id:<{width}}  {r.metrics.latency_ms:6.1f}ms  driver={r.driver}"
        print(line)
        if not r.score.passed:
            for g in list(r.score.gates) + list(r.score.metric_checks):
                if not g.passed:
                    print(f"         - {g.name}: {g.detail}")


def _cmd_list(args: argparse.Namespace) -> int:
    store = _store(args)
    rows = list(store.iter_index())
    if not rows:
        print("(no runs indexed)")
        return 0
    for row in rows:
        print(
            f"{row.run_id}  {row.created_at}  {row.suite_id:<12}  {row.profile_id:<12}  "
            f"{row.passed}/{row.scenario_count} passed"
        )
    return 0


def _cmd_show(args: argparse.Namespace) -> int:
    store = _store(args)
    if not _runs_complete(store, args.run_id):
        return 1
    manifest = store.read_manifest(args.run_id)
    print(f"run={manifest.run_id} suite={manifest.suite_id} git={manifest.git_sha[:12]} dirty={manifest.git_dirty}")
    _print_table(manifest.run_id, store.read_results(args.run_id))
    return 0


def _emit_report(report, args: argparse.Namespace) -> int:
    """Print a comparison report; exit 1 if --gate is set and it regressed."""
    from arena.report import to_json, to_markdown

    print(to_json(report) if args.format == "json" else to_markdown(report))
    if args.gate and report.regression:
        return 1
    return 0


def _cmd_compare(args: argparse.Namespace) -> int:
    from arena.compare import ComparabilityError, compare_runs

    store = _store(args)
    if not _runs_complete(store, args.before, args.after):
        return 2

    try:
        report = compare_runs(
            store.read_manifest(args.before),
            store.read_results(args.before),
            store.read_manifest(args.after),
            store.read_results(args.after),
            varying=args.varying,
            allow_mismatch=set(args.allow_mismatch or []),
        )
    except ComparabilityError as exc:
        print(f"REFUSED: {exc}", file=sys.stderr)
        return 2

    return _emit_report(report, args)


def _cmd_compare_sha(args: argparse.Namespace) -> int:
    from arena.compare import ComparabilityError
    from arena.coordinator import CoordinatorError, compare_shas

    root = args.root or "data/arena"
    try:
        report = compare_shas(
            args.before,
            args.after,
            suite=args.suite,
            profile=args.profile,
            arena_root=root,
            seed=args.seed,
            allow_mismatch=set(args.allow_mismatch or []),
        )
    except CoordinatorError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2
    except ComparabilityError as exc:
        print(f"REFUSED: {exc}", file=sys.stderr)
        return 2

    return _emit_report(report, args)


def _add_judge_args(p: argparse.ArgumentParser) -> None:
    p.add_argument("--judge", choices=["claude-cli", "anthropic", "openai-compat"], default="claude-cli",
                   help="judge backend: Claude Code CLI login (default), Anthropic API, or a local "
                        "OpenAI-compatible server")
    p.add_argument("--judge-model", default=None,
                   help="judge model (default claude-opus-5-5; e.g. claude-haiku-5-5 for cheap runs)")
    p.add_argument("--judge-url", default="http://127.0.0.1:8081/v1", help="endpoint for --judge openai-compat")
    p.add_argument("--effort", choices=["low", "medium", "high", "xhigh", "max"], default=None,
                   help="judge effort (Claude backends)")
    p.add_argument("--workers", type=int, default=4, help="parallel judge calls (default 4)")
    p.add_argument("--no-cache", action="store_true", help="do not reuse cached judge verdicts")
    p.add_argument("--no-pointwise", action="store_true", help="pairwise only (halves judge calls)")
    p.add_argument("--min-margin", type=int, default=2,
                   help="losses minus wins that count as a regression (default 2)")


def _eval_options(args: argparse.Namespace, **overrides: Any):
    from arena.eval import EvalOptions

    opts = EvalOptions(
        judge=args.judge, judge_model=args.judge_model, judge_url=args.judge_url, effort=args.effort,
        workers=args.workers, use_cache=not args.no_cache, pointwise=not args.no_pointwise,
        min_margin=args.min_margin,
    )
    for k, v in overrides.items():
        setattr(opts, k, v)
    return opts


def _cmd_judge(args: argparse.Namespace) -> int:
    from arena.eval import CLOUD_JUDGES, build_judge, volatile_scenarios
    from arena.judging import judge_runs, to_json, to_markdown
    from arena.scoring.backends import JudgeBackendError

    store = _store(args)
    if not _runs_complete(store, args.before, args.after):
        return 2
    opts = _eval_options(args)
    try:
        judge, stats = build_judge(opts, store)
        before_results, after_results = store.read_results(args.before), store.read_results(args.after)
        report = judge_runs(
            store.read_manifest(args.before), before_results,
            store.read_manifest(args.after), after_results,
            judge,
            pointwise=opts.pointwise, min_margin=opts.min_margin, workers=opts.workers,
            redact=opts.judge in CLOUD_JUDGES, volatile=volatile_scenarios(),
        )
    except JudgeBackendError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2
    report.judge_stats = stats.as_dict()
    if not report.scenarios:
        print("no comparable scenarios (judge needs runs of a live suite, e.g. 'answers')", file=sys.stderr)
        return 2

    from arena.store import _secure_mkdir, _write_secure

    out_dir = store.root / "judgements"
    _secure_mkdir(out_dir)
    out_path = out_dir / f"{args.before}__{args.after}.json"
    _write_secure(out_path, to_json(report))
    if args.format == "json":
        print(to_json(report))
    else:
        print(to_markdown(report,
                          {(r.scenario_id, r.repeat_index): r.raw_output for r in before_results},
                          {(r.scenario_id, r.repeat_index): r.raw_output for r in after_results}))
    print(f"stored: {out_path}", file=sys.stderr)
    return 1 if (args.gate and report.regression) else 0


def _cmd_eval(args: argparse.Namespace) -> int:
    from arena.eval import run_eval, summary_lines
    from arena.scoring.backends import JudgeBackendError

    if not args.profile and not args.run:
        print("pass --profile (to run) or --run <run_id> (to judge an existing run)", file=sys.stderr)
        return 2
    store = _store(args)
    profile = _resolve_profile(args.profile) if args.profile else None
    if profile is None:
        if not _runs_complete(store, args.run):
            return 2
        profile = store.read_manifest(args.run).profile
    opts = _eval_options(
        args, suite=args.suite, areas={a.strip() for a in args.area.split(",") if a.strip()} or None if args.area else None,
        repeats=args.repeats, baseline=args.baseline, run_id=args.run, promote=args.promote, seed=args.seed,
    )
    log = _log_stderr
    try:
        outcome = run_eval(profile, opts, store, log=log)
    except (JudgeBackendError, ScenarioError, ValueError) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2
    if args.format == "json":
        from arena.judging import to_json

        print(to_json(outcome.report))
    else:
        print("\n".join(summary_lines(outcome)))
    return 1 if (args.gate and outcome.regression) else 0


def _cmd_baseline(args: argparse.Namespace) -> int:
    from arena.eval import BaselineRegistry

    store = _store(args)
    reg = BaselineRegistry(store)
    if args.set:
        manifest = store.read_manifest(args.set) if store.is_complete(args.set) else None
        if manifest is None:
            print(f"run {args.set!r} not found or incomplete", file=sys.stderr)
            return 2
        reg.set(manifest.suite_id, manifest.profile.id, args.set)
        print(f"baseline {manifest.suite_id}/{manifest.profile.id} = {args.set}")
        return 0
    data = reg.all()
    if not data:
        print("(no baselines - the first full `arena eval` run becomes one)")
    for suite, profiles in sorted(data.items()):
        for pid, run_id in sorted(profiles.items()):
            print(f"{suite:<16} {pid:<24} {run_id}")
    return 0


def _cmd_evals(args: argparse.Namespace) -> int:
    """Judge-score history: one line per stored judgement, oldest first."""
    store = _store(args)
    rows = []
    for path in sorted((store.root / "judgements").glob("*.json")):
        try:
            rep = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        after = rep.get("after_run_id", "")
        if not store.is_complete(after):
            continue
        m = store.read_manifest(after)
        if args.suite and m.suite_id != args.suite:
            continue
        rows.append((m.created_at, m, rep))
    if not rows:
        print("(no judgements yet - run `arena eval`)")
        return 0
    rows.sort(key=lambda r: r[0])
    print(f"{'date':<20} {'run':<28} {'model':<22} {'code':<14} {'score':>5}  W/T/L   baseline")
    for created, m, rep in rows:
        score = rep.get("mean_score_after")
        wtl = f"{rep.get('win', 0)}/{rep.get('tie', 0)}/{rep.get('loss', 0)}" if rep.get("before_run_id") else "-"
        code = m.git_sha[:10] + ("+" if m.git_dirty else "")
        print(f"{created[:19]:<20} {m.run_id:<28} {m.profile.model[:22]:<22} {code:<14} "
              f"{'-' if score is None else f'{score:.2f}':>5}  {wtl:<7} {rep.get('before_run_id') or '-'}"
              + ("  REGRESSION" if rep.get("regression") else ""))
    return 0


def _cmd_tune(args: argparse.Namespace) -> int:
    """Run one live suite under several profiles and rank them by judge score.

    Every profile is graded pointwise on the same rubric (no baseline), so the
    scores are directly comparable across models and parameter variants.
    """
    from arena.eval import CLOUD_JUDGES, build_judge
    from arena.judging import judge_runs
    from arena.scoring.backends import JudgeBackendError

    store = _store(args)
    log = _log_stderr
    opts = _eval_options(args, suite=args.suite, areas={a.strip() for a in args.area.split(",") if a.strip()} or None if args.area else None,
                         repeats=args.repeats, seed=args.seed)
    rows = []
    for spec in [s.strip() for s in args.profiles.split(",") if s.strip()]:
        profile = _resolve_profile(spec)
        log(f"running {args.suite!r} with {profile.id}")
        try:
            manifest, results, _ = ArenaRunner(store).run_suite(
                args.suite, profile, seed=args.seed, categories=opts.areas, repeats=opts.repeats)
            judge, stats = build_judge(opts, store)
            rep = judge_runs(None, None, manifest, results, judge, workers=opts.workers,
                             redact=opts.judge in CLOUD_JUDGES)
        except (JudgeBackendError, ScenarioError) as exc:
            print(f"ERROR ({spec}): {exc}", file=sys.stderr)
            return 2
        lat = sum(r.metrics.latency_ms for r in results) / max(1, len(results)) / 1000
        gates = sum(r.score.passed for r in results)
        rows.append((profile.id, manifest.run_id, rep, lat, gates, len(results)))
        log(f"{profile.id}: score {rep.mean_score_after}")

    rows.sort(key=lambda r: -(r[2].mean_score_after or 0))
    cats = sorted({c for _, _, rep, *_ in rows for c in rep.categories})
    head = "| rank | profile | score | gates | avg s | " + " | ".join(cats) + " |"
    print("# Tuning: " + args.suite + "\n\n" + head)
    print("|" + "---|" * (5 + len(cats)))
    for i, (pid, run_id, rep, lat, gates, n) in enumerate(rows, 1):
        per = []
        for c in cats:
            v = rep.categories.get(c, {}).get("mean_after")
            per.append("-" if v is None else f"{v:.2f}")
        score = "-" if rep.mean_score_after is None else f"{rep.mean_score_after:.2f}"
        print(f"| {i} | {pid} (`{run_id}`) | {score} | {gates}/{n} | {lat:.0f} | " + " | ".join(per) + " |")
    return 0


def _cmd_coverage(args: argparse.Namespace) -> int:
    from arena.coverage import coverage_report, to_json, to_markdown

    report = coverage_report()
    print(to_json(report) if args.format == "json" else to_markdown(report))
    if args.gate and not report.complete:
        return 1
    return 0


def _cmd_tournament(args: argparse.Namespace) -> int:
    from arena.tournament import run_tournament, to_json, to_markdown

    store = _store(args)
    runner = ArenaRunner(store)
    runs_by_profile: dict = {}
    for spec in args.profiles.split(","):
        spec = spec.strip()
        if not spec:
            continue
        profile = _resolve_profile(spec)
        manifest, results, _ = runner.run_suite(args.suite, profile, seed=args.seed, persist=not args.no_store)
        runs_by_profile[profile.id] = (manifest, results)

    report = run_tournament(args.suite, runs_by_profile)
    print(to_json(report) if args.format == "json" else to_markdown(report))
    return 0


def _cmd_history(args: argparse.Namespace) -> int:
    from arena.drift import classify_drift  # noqa: F401 (available for extension)
    from arena.history import HistoryStore

    root = args.root or "data/arena"
    hist = HistoryStore(root)
    timeline = hist.timeline(args.target)
    if not timeline:
        print(f"(no history snapshots for target {args.target!r})")
        return 0
    print(f"# History timeline: {args.target}\n")
    for snap in timeline:
        cov = snap.get("coverage")
        print(f"- {snap.get('date')}  coverage={cov}  fields={len(snap.get('fields', {}))}")
    return 0


def _cmd_retention(args: argparse.Namespace) -> int:
    from arena.retention import delete_run, rebuild_index

    store = _store(args)
    if args.delete:
        try:
            ok = delete_run(store, args.delete)
        except ValueError as e:
            print(str(e), file=sys.stderr)
            return 2
        print(f"deleted {args.delete}" if ok else f"run {args.delete!r} not found")
        return 0 if ok else 1
    if args.rebuild_index:
        n = rebuild_index(store)
        print(f"rebuilt index: {n} runs")
        return 0
    print("nothing to do: pass --delete <run_id> or --rebuild-index", file=sys.stderr)
    return 2


def _cmd_doctor(args: argparse.Namespace) -> int:
    store = _store(args)
    incomplete = store.find_incomplete()
    if not incomplete:
        print("OK: no incomplete run directories")
        return 0
    print("incomplete run directories:")
    for name in incomplete:
        print(f"  {name}")
    return 1


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="arena", description="CrawlLama Model Arena harness")
    parser.add_argument("--root", help="arena data root (default data/arena)")
    sub = parser.add_subparsers(dest="command", required=True)

    sub.add_parser("validate", help="validate all scenarios and suites").set_defaults(func=_cmd_validate)
    sub.add_parser("drivers", help="list registered drivers").set_defaults(func=_cmd_drivers)

    run = sub.add_parser("run", help="run a suite against a profile")
    run.add_argument("--suite", required=True)
    run.add_argument("--profile", required=True, help="built-in id (e.g. mock) or path to a profile JSON")
    run.add_argument("--seed", type=int, default=0)
    run.add_argument("--no-store", action="store_true", help="do not persist the run")
    run.add_argument("--json", action="store_true", help="print the summary as JSON")
    run.set_defaults(func=_cmd_run)

    sub.add_parser("list", help="list indexed runs").set_defaults(func=_cmd_list)

    show = sub.add_parser("show", help="show one run")
    show.add_argument("run_id")
    show.set_defaults(func=_cmd_show)

    comp = sub.add_parser("compare", help="before/after comparison + regression gate")
    comp.add_argument("--before", required=True, help="baseline run id")
    comp.add_argument("--after", required=True, help="candidate run id")
    comp.add_argument(
        "--varying",
        default="code",
        choices=["code", "model", "scenarios", "scorer", "evidence"],
        help="the single dimension expected to differ (default: code)",
    )
    comp.add_argument(
        "--allow-mismatch",
        action="append",
        default=[],
        help="permit a required-equal dimension to differ (repeatable)",
    )
    comp.add_argument("--gate", action="store_true", help="exit non-zero on regression")
    comp.add_argument("--format", choices=["md", "json"], default="md")
    comp.set_defaults(func=_cmd_compare)

    csha = sub.add_parser("compare-sha", help="run a suite at two git SHAs (worktrees) and compare")
    csha.add_argument("--before", required=True, help="baseline git SHA/ref")
    csha.add_argument("--after", required=True, help="candidate git SHA/ref")
    csha.add_argument("--suite", required=True)
    csha.add_argument("--profile", default="mock")
    csha.add_argument("--seed", type=int, default=0)
    csha.add_argument("--allow-mismatch", action="append", default=[])
    csha.add_argument("--gate", action="store_true", help="exit non-zero on regression")
    csha.add_argument("--format", choices=["md", "json"], default="md")
    csha.set_defaults(func=_cmd_compare_sha)

    jdg = sub.add_parser("judge", help="LLM-judged answer A/B of two stored runs (live suites)")
    jdg.add_argument("--before", required=True, help="baseline run id (A)")
    jdg.add_argument("--after", required=True, help="candidate run id (B)")
    _add_judge_args(jdg)
    jdg.add_argument("--gate", action="store_true", help="exit non-zero on regression")
    jdg.add_argument("--format", choices=["md", "json"], default="md")
    jdg.set_defaults(func=_cmd_judge)

    ev = sub.add_parser("eval", help="run a live suite, compare with the baseline, judge, report")
    ev.add_argument("--profile", help="profile JSON to run (e.g. arena/scenarios/profiles/ollama-qwen3-4b.json)")
    ev.add_argument("--run", help="judge this existing run instead of running the suite")
    ev.add_argument("--suite", default="answers-full")
    ev.add_argument("--area", help="comma-separated categories to run (e.g. tools,osint); never promoted")
    ev.add_argument("--repeats", type=int, default=None, help="override every scenario's repeats")
    ev.add_argument("--baseline", help="compare against this run instead of the registered baseline")
    ev.add_argument("--promote", action="store_true",
                    help="make this run the baseline when it is a full run without regression")
    ev.add_argument("--seed", type=int, default=0)
    _add_judge_args(ev)
    ev.add_argument("--gate", action="store_true", help="exit non-zero on regression")
    ev.add_argument("--format", choices=["md", "json"], default="md")
    ev.set_defaults(func=_cmd_eval)

    bl = sub.add_parser("baseline", help="list baselines or set one")
    bl.add_argument("--set", metavar="RUN_ID", help="make this run the baseline for its suite/profile")
    bl.set_defaults(func=_cmd_baseline)

    evs = sub.add_parser("evals", help="judge-score history of stored evals")
    evs.add_argument("--suite", help="only this suite")
    evs.set_defaults(func=_cmd_evals)

    tune = sub.add_parser("tune", help="run a live suite under several profiles and rank by judge score")
    tune.add_argument("--profiles", required=True, help="comma-separated profile paths")
    tune.add_argument("--suite", default="answers-full")
    tune.add_argument("--area", help="comma-separated categories")
    tune.add_argument("--repeats", type=int, default=None)
    tune.add_argument("--seed", type=int, default=0)
    _add_judge_args(tune)
    tune.set_defaults(func=_cmd_tune)

    cov = sub.add_parser("coverage", help="capability coverage report")
    cov.add_argument("--format", choices=["md", "json"], default="md")
    cov.add_argument("--gate", action="store_true", help="exit non-zero if any required capability is uncovered")
    cov.set_defaults(func=_cmd_coverage)

    tour = sub.add_parser("tournament", help="run a suite across profiles and rank them")
    tour.add_argument("--profiles", required=True, help="comma-separated profile ids/paths")
    tour.add_argument("--suite", required=True)
    tour.add_argument("--seed", type=int, default=0)
    tour.add_argument("--no-store", action="store_true")
    tour.add_argument("--format", choices=["md", "json"], default="md")
    tour.set_defaults(func=_cmd_tournament)

    hist = sub.add_parser("history", help="show a target's longitudinal timeline")
    hist.add_argument("--target", required=True)
    hist.set_defaults(func=_cmd_history)

    ret = sub.add_parser("retention", help="delete runs / rebuild the index")
    ret.add_argument("--delete", help="run id to delete (removes all its artifacts)")
    ret.add_argument("--rebuild-index", action="store_true", help="rebuild index.jsonl from surviving runs")
    ret.set_defaults(func=_cmd_retention)

    sub.add_parser("doctor", help="report incomplete run directories").set_defaults(func=_cmd_doctor)
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
