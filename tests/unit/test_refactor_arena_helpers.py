"""Helpers introduced by the arena refactoring pass."""

import pytest

from arena import cli
from arena.budget import Budget, BudgetExhausted, BudgetTracker
from arena.compare import compare_runs, compare_stored_runs
from arena.eval import BaselineRegistry, _promote, judgements_dir
from arena.judging import _judge_stats_text
from arena.schema import MetricBundle, Profile, RunManifest, RunResult, RunSummary, ScenarioScore
from arena.store import ArenaStore, _iter_jsonl, _jsonl

PROFILE = Profile(id="p", provider="ollama", model="m")


def _manifest(run_id: str) -> RunManifest:
    return RunManifest(run_id=run_id, created_at="2026-12-22T00:00:00Z", git_sha="abc", git_dirty=False,
                       config_hash="c", profile=PROFILE, suite_id="s", scenario_set_hash="h", seed=0)


def _store_run(store: ArenaStore, run_id: str, passed: bool) -> None:
    result = RunResult(run_id=run_id, scenario_id="s1", driver="mock", metrics=MetricBundle(success=True),
                       score=ScenarioScore(passed=passed))
    summary = RunSummary(run_id=run_id, created_at="2026-12-22T00:00:00Z", git_sha="abc", git_dirty=False,
                         profile_id="p", provider="ollama", model="m", suite_id="s", scenario_count=1,
                         passed=int(passed), failed=int(not passed))
    store.write_run(_manifest(run_id), [result], summary)


def test_split_csv_drops_blanks_and_strips():
    assert cli._split_csv(" a, ,b ,") == ["a", "b"]
    assert cli._split_csv(None) == []
    assert cli._parse_areas("web, osint,web") == {"web", "osint"}
    assert cli._parse_areas(" , ") is None
    assert cli._parse_areas(None) is None


def test_jsonl_round_trip_skips_blank_lines(tmp_path):
    rows = [ScenarioScore(passed=True), ScenarioScore(passed=False)]
    path = tmp_path / "rows.jsonl"
    path.write_text(_jsonl(rows) + "\n  \n", encoding="utf-8")
    assert list(_iter_jsonl(path, ScenarioScore)) == rows
    assert _jsonl([]) == ""


def test_compare_stored_runs_matches_compare_runs(tmp_path):
    store = ArenaStore(tmp_path)
    _store_run(store, "A", True)
    _store_run(store, "B", False)
    direct = compare_runs(store.read_manifest("A"), store.read_results("A"),
                          store.read_manifest("B"), store.read_results("B"))
    assert compare_stored_runs(store, "A", "B") == direct
    assert direct.regression


def test_budget_reports_first_exceeded_limit_in_order():
    tracker = BudgetTracker(Budget(max_llm_calls=1, max_tokens=10))
    assert tracker.would_exceed(calls=2, tokens=11) == "llm_calls"
    assert tracker.would_exceed(tokens=11) == "tokens"
    assert tracker.would_exceed(cost=1e9) is None
    with pytest.raises(BudgetExhausted) as exc:
        tracker.charge(tokens=11)
    assert (exc.value.limit, exc.value.used, exc.value.cap) == ("tokens", 0.0, 10.0)
    assert tracker.snapshot() == {"llm_calls": 0, "tokens": 0, "cost_usd": 0.0}


def test_judge_stats_text_shows_cost_only_when_reported():
    assert _judge_stats_text({"calls": 7, "cached": 2, "cost_usd": 0.126}) == "7 calls, 2 cached, $0.13"
    assert _judge_stats_text({"calls": 1}) == "1 calls, 0 cached"


def test_promote_rules(tmp_path):
    store = ArenaStore(tmp_path)
    _store_run(store, "A", True)
    registry = BaselineRegistry(store)
    manifest = store.read_manifest("A")

    def promote(**kw):
        notes: list[str] = []
        flags = {"requested": False, "partial": False, "regression": False, "has_baseline": True, **kw}
        return _promote(registry, manifest, notes=notes, **flags), notes

    assert promote() == (False, [])
    assert promote(requested=True, partial=True)[1] == ["not promoted: partial run (--area); promote only full-suite runs"]
    assert promote(requested=True, regression=True)[1] == ["not promoted: regression against the baseline"]
    assert promote(has_baseline=False, partial=True) == (False, [])
    assert registry.get("s", "p") is None
    assert promote(has_baseline=False) == (True, ["first full run - A is now the baseline"])
    assert promote(requested=True) == (True, ["promoted A to baseline"])
    assert registry.get("s", "p") == "A"


def test_judgements_dir_is_created_owner_only(tmp_path):
    path = judgements_dir(ArenaStore(tmp_path))
    assert path == tmp_path / "judgements" and path.is_dir()
    assert path.stat().st_mode & 0o777 == 0o700
