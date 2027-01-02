"""Suite orchestration.

Runs every scenario in a suite (honouring ``repeats``) against one profile with
isolated filesystem state per scenario, captures telemetry events, folds each
:class:`DriverResult` into a :class:`MetricBundle`, applies rules scoring and
writes one atomic run to the store.

State isolation: each scenario/repeat gets a fresh temp ``workdir`` so caches,
memory stores and any other on-disk state never leak across scenarios or into the
user's ``data/`` tree (plan §7).
"""

from __future__ import annotations

import tempfile
import time
from collections.abc import Callable
from contextlib import AbstractContextManager, nullcontext
from pathlib import Path

from arena.config import content_hash
from arena.deadline import ScenarioTimeout, deadline
from arena.drivers import DriverContext, DriverResult, get_driver
from arena.events import EventCollector
from arena.evidence import block_network
from arena.loader import ScenarioError, resolve_suite
from arena.manifest import build_manifest
from arena.schema import (
    Event,
    GateResult,
    MetricBundle,
    Profile,
    RunManifest,
    RunResult,
    RunSummary,
    Scenario,
)
from arena.scoring import score_scenario
from arena.statistics import mean
from arena.store import ArenaStore


class RunInterrupted(KeyboardInterrupt):
    """Ctrl-C during a suite; the scenarios finished until then are stored as *run_id*."""

    def __init__(self, run_id: str, done: int, total: int) -> None:
        super().__init__(f"interrupted after {done} of {total} scenarios; stored as partial run {run_id}")
        self.run_id = run_id


def progress_logger(log: Callable[[str], None]) -> Callable[[int, int, RunResult], None]:
    """A ``progress`` callback that logs one line per finished scenario."""

    def progress(done: int, total: int, r: RunResult) -> None:
        mark = "ok " if r.score.passed else "FAIL"
        failed = [c.name for c in (*r.score.gates, *r.score.metric_checks) if not c.passed]
        # an error explains every other failed check
        reason = f"  ({' '.join((r.metrics.error or ', '.join(failed)).split())[:160]})" if failed else ""
        log(f"  [{done:>3}/{total}] {mark} {r.scenario_id}  {r.metrics.latency_ms / 1000:.0f}s{reason}")

    return progress


class ArenaRunner:
    def __init__(self, store: ArenaStore | None = None) -> None:
        self.store = store or ArenaStore()

    def run_suite(
        self,
        suite_id: str,
        profile: Profile,
        seed: int = 0,
        persist: bool = True,
        *,
        categories: set[str] | None = None,
        repeats: int | None = None,
        progress=None,
    ) -> tuple[RunManifest, list[RunResult], RunSummary]:
        """Run *suite_id*; optionally only *categories*, with *repeats* overriding each scenario's.

        *progress* (optional) is called as ``progress(done, total, result)`` after each scenario.
        """
        scenarios = resolve_suite(suite_id)
        if categories:
            scenarios = [s for s in scenarios if s.category in categories]
            if not scenarios:
                raise ScenarioError(f"suite {suite_id!r} has no scenarios in categories {sorted(categories)}")
        if repeats is not None:
            scenarios = [s.model_copy(update={"repeats": max(1, repeats)}) for s in scenarios]
        manifest = build_manifest(
            profile=profile,
            suite_id=suite_id,
            scenario_set=[s.model_dump() for s in scenarios],
            effective_config=profile.config_overrides,
            seed=seed,
        )

        routing: AbstractContextManager[None] = nullcontext()
        if any(scenario.fixture_mode == "live" for scenario in scenarios):
            from arena.drivers.live import live_network_config
            from utils.tor_mode import verified_tor_scope

            routing = verified_tor_scope(live_network_config(profile))

        results: list[RunResult] = []
        with routing, tempfile.TemporaryDirectory(prefix="arena-run-") as tmp:
            root = Path(tmp)
            total = sum(max(1, s.repeats) for s in scenarios)
            try:
                for scenario in scenarios:
                    for repeat in range(max(1, scenario.repeats)):
                        results.append(
                            self._run_one(manifest.run_id, scenario, seed, root, repeat, profile)
                        )
                        if progress is not None:
                            progress(len(results), total, results[-1])
            except KeyboardInterrupt:
                if not (persist and results):
                    raise
                self._store_partial(manifest, profile, scenarios, results)
                raise RunInterrupted(manifest.run_id, len(results), total) from None

        summary = _summarise(manifest, profile, results)
        if persist:
            events = _flatten_events(results)
            self.store.write_run(manifest, results, summary, events=events)
        return manifest, results, summary

    def _store_partial(
        self, manifest: RunManifest, profile: Profile, scenarios: list[Scenario], results: list[RunResult]
    ) -> None:
        """Keep the answers of an interrupted run; its scenario hash covers only what ran."""
        ran = {r.scenario_id for r in results}
        partial = manifest.model_copy(update={
            "scenario_set_hash": content_hash([s.model_dump() for s in scenarios if s.id in ran])})
        self.store.write_run(partial, results, _summarise(partial, profile, results),
                             events=_flatten_events(results))

    # ------------------------------------------------------------------ #
    def _run_one(
        self,
        run_id: str,
        scenario: Scenario,
        seed: int,
        root: Path,
        repeat: int,
        profile: Profile | None = None,
    ) -> RunResult:
        driver = get_driver(scenario.driver)
        workdir = root / _safe(scenario.id) / str(repeat)
        workdir.mkdir(parents=True, exist_ok=True)
        context = DriverContext(workdir=workdir, seed=seed, repeat=repeat, profile=profile)

        # Deterministic fixture modes must not touch the network; an unexpected
        # connection is a hard failure (plan §7, §20). `live` scenarios opt out.
        allow_hosts = set(scenario.input.get("allow_hosts", []) or [])
        blocked: list[str] = []
        guard = (
            block_network(allow_hosts, blocked=blocked)
            if scenario.fixture_mode in ("pure", "replay")
            else nullcontext()
        )

        collector = EventCollector(scenario.id)
        started = time.perf_counter()
        with collector:
            try:
                with deadline(scenario.timeout_s), guard:
                    result = driver.run(scenario.input, context)
            except ScenarioTimeout:
                result = DriverResult(
                    success=False,
                    error=f"timeout after {scenario.timeout_s} s",
                    structured_output=_crash_output(scenario.input),
                )
            except Exception as exc:  # noqa: BLE001 - a driver crash is a failed scenario, not a crashed run
                result = DriverResult(
                    success=False,
                    error=f"{type(exc).__name__}: {exc}",
                    structured_output=_crash_output(scenario.input),
                )
        latency_ms = (time.perf_counter() - started) * 1000.0

        metrics = _to_metrics(result, latency_ms)
        _enrich_from_events(metrics, collector.events, result.context_window, profile)
        trace = tool_trace(_final_turn(collector.events))
        # for a live agent "no tool called" is a finding of its own, not a missing trace
        if trace or scenario.expect.tools is not None or scenario.driver.startswith("live_"):
            result.structured_output.setdefault("tool_trace", trace)
        score = score_scenario(scenario, metrics, result.raw_output, result.structured_output)
        failed = _run_failures(scenario, result, metrics.error, latency_ms, blocked)
        if failed:
            score.passed = False
            score.gates.extend(failed)
        return RunResult(
            run_id=run_id,
            scenario_id=scenario.id,
            repeat_index=repeat,
            driver=scenario.driver,
            raw_output=result.raw_output,
            structured_output=result.structured_output,
            metrics=metrics,
            score=score,
            events=list(collector.events),
        )


def _run_failures(
    scenario: Scenario, result: DriverResult, error: str | None, latency_ms: float, blocked: list[str]
) -> list[GateResult]:
    """Failed gates for what no scenario expectation covers: timeout, driver error, network use."""
    failed = []
    if 0 < scenario.timeout_s * 1000.0 <= latency_ms:
        # its own gate: a scenario that expects a failure must not pass by timing out
        failed.append(GateResult(
            name="timeout", passed=False, detail=f"{latency_ms / 1000.0:.1f} s, limit {scenario.timeout_s} s"))
    if result.error and not result.success and scenario.expect.hard.success is None:
        # without a success expectation no other gate would notice the error
        failed.append(GateResult(name="driver_error", passed=False, detail=error or ""))
    if blocked:
        # also when the code under test swallowed the exception
        failed.append(GateResult(
            name="network", passed=False, detail="blocked access to " + ", ".join(sorted(set(blocked)))))
    return failed


def _crash_output(scenario_input: dict) -> dict:
    """Query/reference of a scenario whose driver crashed.

    Without them the judge would skip the scenario, so a crashing candidate
    would be scored only on the answers it did produce.
    """
    query = str(scenario_input.get("query") or "").strip()
    if not query:
        turns = scenario_input.get("turns") or []
        if isinstance(turns, list) and turns:
            last = turns[-1]
            query = str(last.get("query", "") if isinstance(last, dict) else last).strip()
    if not query:
        return {}
    return {"query": query, "reference": scenario_input.get("reference")}


def execute_scenario(scenario: Scenario, seed: int = 0, run_id: str = "worker") -> RunResult:
    """Run a single scenario in its own isolated temp dir (used by the worker)."""
    runner = ArenaRunner.__new__(ArenaRunner)  # no store needed for a one-shot
    with tempfile.TemporaryDirectory(prefix="arena-worker-") as tmp:
        return runner._run_one(run_id, scenario, seed, Path(tmp), 0)


def _final_turn(events: list[Event]) -> list[Event]:
    """Events of the scored answer: in a session, those after the last turn began."""
    starts = [i for i, e in enumerate(events) if e.name == "session.turn"]
    return events[starts[-1]:] if starts else events


def tool_trace(events: list[Event]) -> list[str]:
    """Tool names in call order, from ``tool.started`` events."""
    return [str(e.attributes.get("gen_ai.tool.name", "?")) for e in events if e.name == "tool.started"]


def _cost_usd(metrics: MetricBundle, profile: Profile | None) -> float | None:
    """Model cost from the profile's own prices (USD per million tokens); None without them."""
    params = profile.params if profile else {}
    price_in, price_out = params.get("usd_per_mtok_in"), params.get("usd_per_mtok_out")
    tokens_in, tokens_out = metrics.tokens_in, metrics.tokens_out
    if price_in is None or price_out is None or tokens_in is None or tokens_out is None:
        return None
    return (tokens_in * float(price_in) + tokens_out * float(price_out)) / 1_000_000


def _enrich_from_events(
    metrics: MetricBundle,
    events: list[Event],
    context_window: int | None = None,
    profile: Profile | None = None,
) -> None:
    """Fold event-derived signals (token usage, tool calls) into the bundle.

    Driver-supplied values win; event-derived values fill the gaps. This lets a
    driver that just runs the real agent get token accounting "for free" from the
    instrumented LLM clients.
    """
    from arena.collectors import collect_usage

    usage = collect_usage(events)
    if usage.token_source:  # calls without reported usage stay "not measured", not 0
        if metrics.tokens_in is None:
            metrics.tokens_in = usage.tokens_in
        if metrics.tokens_out is None:
            metrics.tokens_out = usage.tokens_out
        if metrics.token_source is None:
            metrics.token_source = usage.token_source
        if context_window and usage.peak_call_tokens:
            metrics.context_utilisation = usage.peak_call_tokens / context_window
    metrics.cost_usd = _cost_usd(metrics, profile)
    if not metrics.tool_calls:
        metrics.tool_calls = len(tool_trace(events))


def _to_metrics(result: DriverResult, latency_ms: float) -> MetricBundle:
    return MetricBundle(
        latency_ms=latency_ms,
        tokens_in=result.tokens_in,
        tokens_out=result.tokens_out,
        token_source=result.token_source,
        final_confidence=result.final_confidence,
        coverage=result.coverage,
        tool_calls=result.tool_calls,
        cache_hit=result.cache_hit,
        escalated=result.escalated,
        escalation_attempts=result.escalation_attempts,
        final_complexity=result.final_complexity,
        success=result.success,
        error=result.error,
        extra=dict(result.extra_metrics),
    )


def _summarise(manifest: RunManifest, profile: Profile, results: list[RunResult]) -> RunSummary:
    passed = sum(1 for r in results if r.score.passed)
    failed = len(results) - passed
    mean_latency = mean(r.metrics.latency_ms for r in results) or 0.0
    return RunSummary(
        run_id=manifest.run_id,
        created_at=manifest.created_at,
        git_sha=manifest.git_sha,
        git_dirty=manifest.git_dirty,
        profile_id=profile.id,
        provider=profile.provider,
        model=profile.model,
        suite_id=manifest.suite_id,
        scenario_count=len(results),
        passed=passed,
        failed=failed,
        mean_latency_ms=mean_latency,
        config_hash=manifest.config_hash,
    )


def _flatten_events(results: list[RunResult]) -> list[Event]:
    return [e for r in results for e in r.events]


def _safe(name: str) -> str:
    return "".join(c if c.isalnum() or c in "._-" else "_" for c in name)
