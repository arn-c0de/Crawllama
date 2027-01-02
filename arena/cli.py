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
import contextlib
import json
import sys
from pathlib import Path
from typing import Any

from arena.drivers import known_drivers
from arena.loader import ScenarioError, validate_all
from arena.runner import ArenaRunner, progress_logger
from arena.schema import Profile, code_label, dump_json
from arena.scoring.backends import DEFAULT_JUDGE_URL
from arena.store import DEFAULT_ARENA_ROOT, ArenaStore, write_secure
from utils.tor_mode import TorError, verified_tor_scope

# Built-in profiles usable by id without a file.
_BUILTIN_PROFILES: dict[str, Profile] = {
    "mock": Profile(id="mock", provider="mock", model="mock"),
}


def _resolve_profile(spec: str) -> Profile:
    if spec in _BUILTIN_PROFILES:
        return _BUILTIN_PROFILES[spec]
    path = Path(spec)
    if path.exists():
        try:
            return Profile.model_validate(json.loads(path.read_text(encoding="utf-8")))
        except (OSError, ValueError) as exc:
            raise SystemExit(f"invalid profile {spec}: {exc}") from exc
    raise SystemExit(f"unknown profile {spec!r} (built-ins: {sorted(_BUILTIN_PROFILES)}; or pass a JSON path)")


def _resolve_profiles(specs: str) -> list[Profile]:
    """All profiles of a comparison, checked before the first (long) run starts."""
    profiles = [_resolve_profile(spec) for spec in _split_csv(specs)]
    ids = [p.id for p in profiles]
    if not ids:
        raise SystemExit("--profiles names no profile")
    if len(set(ids)) != len(ids):
        raise SystemExit(f"profile ids must differ, got {ids}")
    return profiles


def _store(args: argparse.Namespace) -> ArenaStore:
    """The run store under ``--root``, or the default location."""
    return ArenaStore(args.root) if args.root else ArenaStore()


def _root(args: argparse.Namespace) -> str:
    return args.root or str(DEFAULT_ARENA_ROOT)


def _split_csv(spec: str | None) -> list[str]:
    """The non-blank, stripped items of a comma-separated option value."""
    return [item.strip() for item in (spec or "").split(",") if item.strip()]


def _parse_areas(spec: str | None) -> set[str] | None:
    """Comma-separated ``--area`` value as a set; None when nothing is selected."""
    return set(_split_csv(spec)) or None


def _log_stderr(message: str) -> None:
    """Progress output for long eval runs; stdout stays free for results."""
    print(message, file=sys.stderr)


def _runs_complete(store: ArenaStore, *run_ids: str) -> bool:
    """True if every run exists and is complete; otherwise report the first gap."""
    for run_id in run_ids:
        try:
            store.require_complete(run_id)
        except ValueError as exc:
            print(exc, file=sys.stderr)
            return False
    return True


def _fail(exc: Exception, label: str = "ERROR") -> int:
    """Report *exc* on stderr; the exit code for a command that could not run."""
    print(f"{label}: {exc}", file=sys.stderr)
    return 2


def _gate_exit(args: argparse.Namespace, regressed: bool) -> int:
    """Exit 1 only if ``--gate`` is set and the check it guards failed."""
    return 1 if (args.gate and regressed) else 0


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
    # with --json, stdout is parsed by compare-sha; code under test may print
    quiet = contextlib.redirect_stdout(sys.stderr) if args.json else contextlib.nullcontext()
    try:
        with quiet:
            manifest, results, summary = runner.run_suite(
                args.suite, profile, seed=args.seed, persist=not args.no_store,
                categories=_parse_areas(args.area), repeats=args.repeats,
                progress=None if profile.provider == "mock" else progress_logger(_log_stderr),
            )
    except (ScenarioError, TorError) as exc:
        return _fail(exc)

    if args.json:
        print(dump_json(summary))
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


def _print_report(report: Any, args: argparse.Namespace, to_json: Any, to_markdown: Any) -> None:
    """Print *report* in the ``--format`` the user asked for."""
    print(to_json(report) if args.format == "json" else to_markdown(report))


def _emit_report(report, args: argparse.Namespace) -> int:
    """Print a comparison report; exit 1 if --gate is set and it regressed."""
    from arena.report import to_json, to_markdown

    _print_report(report, args, to_json, to_markdown)
    return _gate_exit(args, report.regression)


def _cmd_compare(args: argparse.Namespace) -> int:
    from arena.compare import ComparabilityError, compare_stored_runs

    store = _store(args)
    if not _runs_complete(store, args.before, args.after):
        return 2

    try:
        report = compare_stored_runs(
            store, args.before, args.after, varying=args.varying, allow_mismatch=set(args.allow_mismatch or [])
        )
    except ComparabilityError as exc:
        return _fail(exc, "REFUSED")

    return _emit_report(report, args)


def _cmd_compare_sha(args: argparse.Namespace) -> int:
    from arena.compare import ComparabilityError
    from arena.coordinator import CoordinatorError, compare_shas

    try:
        report = compare_shas(
            args.before,
            args.after,
            suite=args.suite,
            profile=args.profile,
            arena_root=_root(args),
            seed=args.seed,
            allow_mismatch=set(args.allow_mismatch or []),
        )
    except CoordinatorError as exc:
        return _fail(exc)
    except ComparabilityError as exc:
        return _fail(exc, "REFUSED")

    return _emit_report(report, args)


def _add_judge_args(p: argparse.ArgumentParser) -> None:
    p.add_argument("--judge", choices=["claude-cli", "anthropic", "openai-compat"], default="claude-cli",
                   help="judge backend: Claude Code CLI login (default), Anthropic API, or a local "
                        "OpenAI-compatible server")
    p.add_argument("--judge-model", default=None,
                   help="judge model (default claude-opus-5-5; e.g. claude-haiku-5-5 for cheap runs)")
    p.add_argument("--judge-url", default=DEFAULT_JUDGE_URL, help="endpoint for --judge openai-compat")
    p.add_argument("--effort", choices=["low", "medium", "high", "xhigh", "max"], default=None,
                   help="judge effort (Claude backends)")
    p.add_argument("--workers", type=int, default=4, help="parallel judge calls (default 4)")
    p.add_argument("--no-cache", action="store_true", help="do not reuse cached judge verdicts")
    p.add_argument("--no-pointwise", action="store_true", help="pairwise only (halves judge calls)")
    p.add_argument("--min-margin", type=int, default=2,
                   help="scenarios lost minus won that count as a regression (default 2)")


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
    from arena.drivers.live import live_network_config
    from arena.eval import _answers, _inconclusive, build_judge, judgements_dir, unanswered, volatile_scenarios
    from arena.judging import judge_runs, to_json, to_markdown
    from arena.scoring.backends import JudgeBackendError

    store = _store(args)
    if not _runs_complete(store, args.before, args.after):
        return 2
    opts = _eval_options(args)
    try:
        before_manifest, before_results = store.read_run(args.before)
        after_manifest, after_results = store.read_run(args.after)
        with verified_tor_scope(live_network_config(before_manifest.profile, after_manifest.profile)):
            judge, stats = build_judge(opts, store)
            report = judge_runs(
                before_manifest, before_results, after_manifest, after_results, judge,
                pointwise=opts.pointwise, min_margin=opts.min_margin, workers=opts.workers,
                redact=opts.redact_answers, volatile=volatile_scenarios(),
            )
    except (JudgeBackendError, TorError) as exc:
        return _fail(exc)
    report.judge_stats = stats.as_dict()
    if not report.scenarios:
        print("no comparable scenarios (judge needs runs of a live suite, e.g. 'answers')", file=sys.stderr)
        return 2

    out_path = judgements_dir(store) / f"{args.before}__{args.after}.json"
    write_secure(out_path, to_json(report))
    if args.format == "json":
        print(to_json(report))
    else:
        print(to_markdown(report, _answers(before_results), _answers(after_results)))
    print(f"stored: {out_path}", file=sys.stderr)
    _warn_uncalibrated(args, store, report)
    inconclusive = _inconclusive(report, pointwise=opts.pointwise, has_baseline=True,
                                 missing=unanswered(after_results))
    if inconclusive:
        print(f"inconclusive: {inconclusive}", file=sys.stderr)
    return _judge_gate_exit(args, report.regression, bool(inconclusive))


def _judge_gate_exit(args: argparse.Namespace, regressed: bool, inconclusive: bool) -> int:
    """Like ``_gate_exit``, but a gate must not pass when (almost) nothing was judged."""
    return _gate_exit(args, regressed) or (2 if args.gate and inconclusive else 0)


def _warn_uncalibrated(args: argparse.Namespace, store: ArenaStore, report) -> None:
    """A gate still works with an uncalibrated judge, but not silently."""
    if not args.gate:
        return
    from arena.calibration_set import gate_warning

    warning = gate_warning(store, report.judge_model, report.judge_prompt_version)
    if warning:
        print(f"warning: {warning}", file=sys.stderr)


def _write_calibration_samples(args: argparse.Namespace, store: ArenaStore, path: Path) -> int:
    """``judge-calibrate --from-runs``: collect answers to label into a new sample file."""
    from arena import calibration_set as cs

    if path.exists():  # may hold labels
        print(f"{path} exists; choose another file with --samples", file=sys.stderr)
        return 2
    run_ids = _split_csv(args.from_runs)
    if not _runs_complete(store, *run_ids):
        return 2
    entries = cs.build_samples([store.read_run(r)[1] for r in run_ids], args.limit)
    if not entries:
        print("these runs contain no answers to label", file=sys.stderr)
        return 2
    cs.write_entries(path, entries)
    print(f"{len(entries)} answers written to {path}; label them with: arena judge-calibrate --label")
    return 0


def _label_calibration_samples(path: Path) -> int:
    """``judge-calibrate --label``: ask for a label per answer until done or stopped."""
    from arena import calibration_set as cs
    from utils.patterns import strip_control_chars

    try:
        left = cs.label_entries(path, input, lambda text: print(strip_control_chars(text)))
    except (EOFError, KeyboardInterrupt):
        print("\nstopped; labels given so far are saved")
        return 0
    print(f"{left} answers still without a label")
    return 0


def _cmd_judge_calibrate(args: argparse.Namespace) -> int:
    from arena import calibration_set as cs
    from arena.eval import build_judge
    from arena.scoring.backends import JudgeBackendError
    from arena.scoring.calibration import calibrate

    store = _store(args)
    path = Path(args.samples) if args.samples else cs.calibration_dir(store) / "samples.json"
    try:
        if args.from_runs:
            return _write_calibration_samples(args, store, path)
        if args.label:
            return _label_calibration_samples(path)
        samples = cs.labelled(cs.read_entries(path))
        if not samples:
            print(f"{path} has no labels yet; use --label", file=sys.stderr)
            return 2
        judge, _stats = build_judge(_eval_options(args), store)
        result = calibrate(judge, samples, workers=args.workers)
    except (JudgeBackendError, ValueError) as exc:
        return _fail(exc)
    stored = cs.save_result(store, result)
    print(f"judge {result.judge_model} (prompt {result.prompt_version}): agreement {result.agreement:.0%} "
          f"on {result.sample_count} answers, {result.failures} failed calls")
    print(f"good rated bad: {result.confusion['good_bad']}, bad rated good: {result.confusion['bad_good']}")
    print("calibrated" if result.calibrated else
          f"NOT calibrated (needs {result.threshold:.0%} agreement, both labels and no failed calls)")
    print(f"stored: {stored}", file=sys.stderr)
    return 0 if result.calibrated else 1


def _cmd_eval(args: argparse.Namespace) -> int:
    from arena.drivers.live import live_network_config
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
        args, suite=args.suite, areas=_parse_areas(args.area),
        repeats=args.repeats, baseline=args.baseline, run_id=args.run, promote=args.promote, seed=args.seed,
    )
    try:
        with verified_tor_scope(live_network_config(profile)):
            outcome = run_eval(profile, opts, store, log=_log_stderr)
    except (JudgeBackendError, ScenarioError, TorError, ValueError) as exc:
        return _fail(exc)
    if args.format == "json":
        from arena.judging import to_json

        print(to_json(outcome.report))
    else:
        print("\n".join(summary_lines(outcome)))
    _warn_uncalibrated(args, store, outcome.report)
    return _judge_gate_exit(args, outcome.regression, outcome.inconclusive)


def _cmd_baseline(args: argparse.Namespace) -> int:
    from arena.eval import BaselineRegistry

    store = _store(args)
    reg = BaselineRegistry(store)
    if args.set:
        if not _runs_complete(store, args.set):
            return 2
        manifest = store.read_manifest(args.set)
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
    from arena.judging import _f

    store = _store(args)
    rows = []
    for path in sorted((store.root / "judgements").glob("*.json")):
        try:
            rep = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        after = rep.get("after_run_id", "") if isinstance(rep, dict) else ""
        try:
            m = store.read_manifest(after)
        except (OSError, ValueError):  # deleted, incomplete or unreadable run
            continue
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
        code = code_label(m, 10, dirty="+")
        print(f"{created[:19]:<20} {m.run_id:<28} {m.profile.model[:22]:<22} {code:<14} "
              f"{_f(score):>5}  {wtl:<7} {rep.get('before_run_id') or '-'}"
              + ("  REGRESSION" if rep.get("regression") else ""))
    return 0


def _cmd_tune(args: argparse.Namespace) -> int:
    """Run one live suite under several profiles and rank them by judge score.

    Every profile is graded pointwise on the same rubric (no baseline), so the
    scores are directly comparable across models and parameter variants.
    """
    from arena.drivers.live import live_network_config
    from arena.eval import build_judge, volatile_scenarios
    from arena.judging import judge_runs
    from arena.scoring.backends import JudgeBackendError

    if args.no_pointwise:
        print("tune ranks by pointwise score; --no-pointwise does not apply", file=sys.stderr)
        return 2
    profiles = _resolve_profiles(args.profiles)
    store = _store(args)
    log = _log_stderr
    opts = _eval_options(args, suite=args.suite, areas=_parse_areas(args.area),
                         repeats=args.repeats, seed=args.seed)
    rows: list[tuple] = []
    for profile in profiles:
        log(f"running {args.suite!r} with {profile.id}")
        try:
            with verified_tor_scope(live_network_config(profile)):
                judge, _stats = build_judge(opts, store)  # first: a missing judge must not cost a run
                manifest, results, summary = ArenaRunner(store).run_suite(
                    args.suite, profile, seed=args.seed, categories=opts.areas, repeats=opts.repeats,
                    progress=progress_logger(log))
                rep = judge_runs(None, None, manifest, results, judge, workers=opts.workers,
                                 pointwise=opts.pointwise, min_margin=opts.min_margin, seed=opts.seed,
                                 redact=opts.redact_answers, volatile=volatile_scenarios())
        except (JudgeBackendError, ScenarioError, TorError) as exc:
            print(f"ERROR ({profile.id}): {exc}", file=sys.stderr)
            if rows:  # keep what the finished profiles already cost
                _print_tune_table(args.suite, rows)
            return 2
        rows.append((profile.id, manifest.run_id, rep, summary.mean_latency_ms / 1000,
                     summary.passed, summary.scenario_count))
        log(f"{profile.id}: score {rep.mean_score_after}")

    _print_tune_table(args.suite, rows)
    return 0


def _print_tune_table(suite: str, rows: list[tuple]) -> None:
    """Markdown ranking, best judge score first, one column per category."""
    from arena.judging import _f

    rows.sort(key=lambda r: -(r[2].mean_score_after or 0))
    cats = sorted({c for _, _, rep, *_ in rows for c in rep.categories})
    head = "| rank | profile | score | gates | avg s | " + " | ".join(cats) + " |"
    print("# Tuning: " + suite + "\n\n" + head)
    print("|" + "---|" * (5 + len(cats)))
    for i, (pid, run_id, rep, lat, gates, n) in enumerate(rows, 1):
        per = [_f(rep.categories.get(c, {}).get("mean_after")) for c in cats]
        print(f"| {i} | {pid} (`{run_id}`) | {_f(rep.mean_score_after)} | {gates}/{n} | {lat:.0f} | "
              + " | ".join(per) + " |")


def _cmd_coverage(args: argparse.Namespace) -> int:
    from arena.coverage import coverage_report, to_json, to_markdown

    report = coverage_report()
    _print_report(report, args, to_json, to_markdown)
    return _gate_exit(args, not report.complete)


def _cmd_tournament(args: argparse.Namespace) -> int:
    from arena.tournament import run_tournament, to_json, to_markdown

    store = _store(args)
    runner = ArenaRunner(store)
    runs_by_profile: dict = {}
    for profile in _resolve_profiles(args.profiles):
        try:
            manifest, results, _ = runner.run_suite(args.suite, profile, seed=args.seed, persist=not args.no_store)
        except (ScenarioError, TorError) as exc:
            return _fail(exc)
        runs_by_profile[profile.id] = (manifest, results)

    report = run_tournament(args.suite, runs_by_profile)
    _print_report(report, args, to_json, to_markdown)
    return 0


def _cmd_history(args: argparse.Namespace) -> int:
    from arena.history import HistoryStore

    timeline = HistoryStore(_root(args)).timeline(args.target)
    if not timeline:
        print(f"(no history snapshots for target {args.target!r})")
        return 0
    print(f"# History timeline: {args.target}\n")
    for snap in timeline:
        print(f"- {snap.get('date')}  coverage={snap.get('coverage')}  fields={len(snap.get('fields', {}))}")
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


def _add_seed_arg(p: argparse.ArgumentParser) -> None:
    p.add_argument("--seed", type=int, default=0)


def _add_gate_arg(p: argparse.ArgumentParser, help_text: str = "exit non-zero on regression") -> None:
    p.add_argument("--gate", action="store_true", help=help_text)


def _add_format_arg(p: argparse.ArgumentParser) -> None:
    p.add_argument("--format", choices=["md", "json"], default="md")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="arena", description="CrawlLama Model Arena harness")
    parser.add_argument("--root", help="arena data root (default data/arena)")
    sub = parser.add_subparsers(dest="command", required=True)

    sub.add_parser("validate", help="validate all scenarios and suites").set_defaults(func=_cmd_validate)
    sub.add_parser("drivers", help="list registered drivers").set_defaults(func=_cmd_drivers)

    run = sub.add_parser("run", help="run a suite against a profile")
    run.add_argument("--suite", required=True)
    run.add_argument("--profile", required=True, help="built-in id (e.g. mock) or path to a profile JSON")
    run.add_argument("--area", help="comma-separated categories to run (e.g. session,code)")
    run.add_argument("--repeats", type=int, default=None, help="override every scenario's repeats")
    _add_seed_arg(run)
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
    _add_gate_arg(comp)
    _add_format_arg(comp)
    comp.set_defaults(func=_cmd_compare)

    csha = sub.add_parser("compare-sha", help="run a suite at two git SHAs (worktrees) and compare")
    csha.add_argument("--before", required=True, help="baseline git SHA/ref")
    csha.add_argument("--after", required=True, help="candidate git SHA/ref")
    csha.add_argument("--suite", required=True)
    csha.add_argument("--profile", default="mock")
    _add_seed_arg(csha)
    csha.add_argument("--allow-mismatch", action="append", default=[])
    _add_gate_arg(csha)
    _add_format_arg(csha)
    csha.set_defaults(func=_cmd_compare_sha)

    jdg = sub.add_parser("judge", help="LLM-judged answer A/B of two stored runs (live suites)")
    jdg.add_argument("--before", required=True, help="baseline run id (A)")
    jdg.add_argument("--after", required=True, help="candidate run id (B)")
    _add_judge_args(jdg)
    _add_gate_arg(jdg)
    _add_format_arg(jdg)
    jdg.set_defaults(func=_cmd_judge)

    cal = sub.add_parser("judge-calibrate", help="measure how well the judge agrees with answers you labelled")
    step = cal.add_mutually_exclusive_group()
    step.add_argument("--from-runs", help="comma-separated run ids: write their answers to the sample file")
    step.add_argument("--label", action="store_true", help="label the answers of the sample file one by one")
    cal.add_argument("--samples", help="sample file (default data/arena/calibration/samples.json)")
    cal.add_argument("--limit", type=int, default=24, help="answers taken by --from-runs (default 24)")
    _add_judge_args(cal)
    cal.set_defaults(func=_cmd_judge_calibrate)

    ev = sub.add_parser("eval", help="run a live suite, compare with the baseline, judge, report")
    ev.add_argument("--profile", help="profile JSON to run (e.g. arena/scenarios/profiles/ollama-qwen3-4b.json)")
    ev.add_argument("--run", help="judge this existing run instead of running the suite")
    ev.add_argument("--suite", default="answers-full")
    ev.add_argument("--area", help="comma-separated categories to run (e.g. web,reasoning); never promoted")
    ev.add_argument("--repeats", type=int, default=None, help="override every scenario's repeats")
    ev.add_argument("--baseline", help="compare against this run instead of the registered baseline")
    ev.add_argument("--promote", action="store_true",
                    help="make this run the baseline when it is a full run without regression")
    _add_seed_arg(ev)
    _add_judge_args(ev)
    _add_gate_arg(ev)
    _add_format_arg(ev)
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
    _add_seed_arg(tune)
    _add_judge_args(tune)
    tune.set_defaults(func=_cmd_tune)

    cov = sub.add_parser("coverage", help="capability coverage report")
    _add_format_arg(cov)
    _add_gate_arg(cov, help_text="exit non-zero if any required capability is uncovered")
    cov.set_defaults(func=_cmd_coverage)

    tour = sub.add_parser("tournament", help="run a suite across profiles and rank them")
    tour.add_argument("--profiles", required=True, help="comma-separated profile ids/paths")
    tour.add_argument("--suite", required=True)
    _add_seed_arg(tour)
    tour.add_argument("--no-store", action="store_true")
    _add_format_arg(tour)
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
    try:
        return _main(argv)
    except KeyboardInterrupt as exc:
        print(str(exc) or "interrupted", file=sys.stderr)
        return 130


def _main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    judges = {"judge", "judge-calibrate", "eval", "tune"}
    if args.command in judges | {"run", "tournament", "compare-sha"}:
        from dotenv import load_dotenv

        from arena.drivers.live import _REPO_ROOT, _load_base_config
        from utils.tor_mode import is_tor_enabled, load_tor_config

        load_dotenv(_REPO_ROOT / ".env")
        try:
            if args.command == "compare-sha" and args.profile != "mock":
                if is_tor_enabled() or load_tor_config(_load_base_config()).enabled:
                    return _fail(RuntimeError("Live worktree comparisons are unavailable in Tor mode"))
            if args.command == "judge-calibrate" and not (args.from_runs or args.label):
                with verified_tor_scope(_load_base_config()):
                    return args.func(args)
        except TorError as exc:
            return _fail(exc)
    return args.func(args)


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
