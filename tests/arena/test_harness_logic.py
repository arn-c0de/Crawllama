"""Gates, judge parsing and worker behaviour that used to give wrong verdicts."""

import argparse
import io
import json
import socket
import subprocess
from types import SimpleNamespace

import pytest

from arena import cli, judging, worker
from arena import runner as runner_mod
from arena.compare import compare_runs
from arena.config import content_hash
from arena.drivers.base import DriverContext, DriverResult
from arena.drivers.live import _answer_result, answer_checks
from arena.drivers.tool import ToolDriver
from arena.eval import BaselineRegistry, EvalOptions, _is_partial, run_eval
from arena.evidence import NetworkAccessError, block_network
from arena.judging import judge_runs, newly_failing
from arena.loader import resolve_suite
from arena.manifest import dirty_tree_hash
from arena.report import to_markdown
from arena.runner import execute_scenario
from arena.scenarios import build_answers_full
from arena.schema import (
    GateResult,
    MetricBundle,
    Profile,
    RunManifest,
    RunResult,
    RunSummary,
    Scenario,
    ScenarioScore,
    code_label,
)
from arena.scoring import judge as judge_mod
from arena.scoring.judge import Judge, JudgeBackendError, _extract_json
from arena.store import ArenaStore
from core import telemetry

PROFILE = Profile(id="p", provider="ollama", model="m")


def _manifest(run_id):
    return RunManifest(run_id=run_id, created_at="2027-01-01T00:00:00Z", git_sha="abc", git_dirty=False,
                       config_hash="c", profile=PROFILE, suite_id="answers-full", scenario_set_hash="s", seed=0)


def _result(run_id, sid, answer, repeat=0):
    return RunResult(run_id=run_id, scenario_id=sid, repeat_index=repeat, driver="live_agent", raw_output=answer,
                     structured_output={"query": f"Q {sid}"}, metrics=MetricBundle(success=bool(answer)),
                     score=ScenarioScore(passed=bool(answer)))


def _judge(good=0.9, bad=0.3, calls=None):
    """Prefers the answer containing GOOD."""
    def complete(prompt):
        if calls is not None:
            calls.append(prompt)
        if "Response 1:" in prompt:
            first, second = prompt.split("Response 1:")[1].split("Response 2:")
            if ("GOOD" in first) == ("GOOD" in second):
                return '{"winner": "tie"}'
            return json.dumps({"winner": "first" if "GOOD" in first else "second"})
        return json.dumps({"score": good if "GOOD" in prompt else bad})
    return Judge(complete, model="fake")


def _compare(before, after, judge, **kwargs):
    return judge_runs(_manifest("A"), before, _manifest("B"), after, judge, categories={}, **kwargs)


# --------------------------------------------------------------------------- #
# regression gate                                                              #
# --------------------------------------------------------------------------- #
def test_repeats_of_one_scenario_count_as_one_loss():
    def run(run_id, flipped):
        return ([_result(run_id, "flip", flipped, i) for i in range(3)]
                + [_result(run_id, f"s{n}", "same", i) for n in range(6) for i in range(3)])

    rep = _compare(run("A", "GOOD"), run("B", "bad"), _judge(), pointwise=False)
    assert rep.loss == 3 and not rep.regression


def test_two_scenarios_lost_in_every_repeat_are_a_regression():
    before = [_result("A", s, "GOOD", i) for s in ("x", "y") for i in range(3)]
    after = [_result("B", s, "bad", i) for s in ("x", "y") for i in range(3)]
    assert _compare(before, after, _judge(), pointwise=False).regression


@pytest.mark.parametrize(("count", "expected"), [(1, False), (4, False), (5, True)])
def test_score_interval_needs_enough_scenarios(count, expected):
    before = [_result("A", f"s{i}", "GOOD") for i in range(count)]
    after = [_result("B", f"s{i}", "bad") for i in range(count)]
    rep = _compare(before, after, _judge(good=0.80, bad=0.79), min_margin=99)
    assert rep.score_delta_ci is not None
    assert rep.score_delta_significant is expected and rep.regression is expected


def test_score_means_use_only_answers_graded_on_both_sides():
    def complete(prompt):
        if "Response 1:" in prompt:
            return '{"winner": "tie"}'
        return "no verdict" if "BROKEN" in prompt else '{"score": 0.5}' if "easy" in prompt else '{"score": 0.1}'

    before = [_result("A", "s1", "easy 1"), _result("A", "s2", "hard 1")]
    after = [_result("B", "s1", "easy 2"), _result("B", "s2", "BROKEN")]
    rep = _compare(before, after, Judge(complete))
    assert rep.mean_score_before == rep.mean_score_after == pytest.approx(0.5)
    assert rep.categories["misc"]["mean_before"] == pytest.approx(0.5)


def test_identical_answers_need_one_judge_call():
    calls = []
    rep = _compare([_result("A", "s", "same")], [_result("B", "s", "same")], _judge(calls=calls))
    assert rep.tie == 1 and len(calls) == 1
    assert rep.scenarios[0].score_before == rep.scenarios[0].score_after == pytest.approx(0.3)


# --------------------------------------------------------------------------- #
# judge replies                                                                #
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize(("reply", "score"), [
    ({"criteria": {"correctness": 7, "language": 1.0}, "score": 0.1}, 0.1),
    ({"criteria": {"language": 1.0}}, None),
    ({"criteria": {"correctness": 0.5}}, 0.5),
    ({"criteria": dict.fromkeys(judge_mod.CRITERIA_WEIGHTS, 0.5), "score": 50}, 0.5),
])
def test_partial_criteria_do_not_inflate_the_score(reply, score):
    assert Judge(lambda _p: json.dumps(reply)).pointwise("q", "a").score == score


def test_json_is_found_between_other_braces():
    assert _extract_json('Using {x}: {"winner": "tie"} as in {y}') == {"winner": "tie"}
    assert _extract_json("{} {nothing}") is None


def test_backend_error_is_retried_once(monkeypatch):
    monkeypatch.setattr(judge_mod, "RETRY_DELAY_S", 0)
    replies = [JudgeBackendError("busy"), '{"score": 0.4}', JudgeBackendError("down"), JudgeBackendError("down")]

    def complete(_prompt):
        reply = replies.pop(0)
        if isinstance(reply, Exception):
            raise reply
        return reply

    judge = Judge(complete)
    assert judge.pointwise("q", "a").score == 0.4
    with pytest.raises(JudgeBackendError, match="down"):
        judge.pointwise("q", "a")


def test_second_order_is_skipped_after_a_failed_first():
    calls = []
    blind = Judge(lambda p: calls.append(p) or "nope").pairwise_blind("q", "a", "b")
    assert blind.failed and len(calls) == 2  # one question, retried once


# --------------------------------------------------------------------------- #
# eval pipeline                                                                #
# --------------------------------------------------------------------------- #
def _store_run(store, run_id, answers):
    results = [_result(run_id, sid, a) for sid, a in answers.items()]
    store.write_run(_manifest(run_id), results, RunSummary(
        run_id=run_id, created_at="2027-01-01T00:00:00Z", git_sha="abc", git_dirty=False, profile_id="p",
        provider="ollama", model="m", suite_id="answers-full", scenario_count=len(results),
        passed=len(results), failed=0))


def _eval(store, run_id, **opts):
    return run_eval(PROFILE, EvalOptions(run_id=run_id, workers=1, **opts), store,
                    log=lambda _m: None, judge=_judge())


def test_run_without_answers_never_becomes_the_baseline(tmp_path):
    store = ArenaStore(tmp_path)
    _store_run(store, "DOWN", {f"s{i}": "" for i in range(4)})
    out = _eval(store, "DOWN")
    assert out.inconclusive and not out.promoted
    assert BaselineRegistry(store).get("answers-full", "p") is None


def test_first_run_is_graded_even_with_pairwise_only(tmp_path):
    store = ArenaStore(tmp_path)
    _store_run(store, "R1", {"s1": "GOOD"})
    assert _eval(store, "R1", pointwise=False).report.mean_score_after == pytest.approx(0.9)


def test_missing_judge_is_reported_before_the_suite_runs(tmp_path, monkeypatch):
    def no_judge(*_args):
        raise JudgeBackendError("not installed")

    monkeypatch.setattr("arena.eval.build_judge", no_judge)
    monkeypatch.setattr("arena.eval._candidate_run", lambda *_a: pytest.fail("suite ran first"))
    with pytest.raises(JudgeBackendError):
        run_eval(PROFILE, EvalOptions(), ArenaStore(tmp_path), log=lambda _m: None)


def test_partial_run_is_recognised_despite_removed_scenarios():
    ids = [s.id for s in resolve_suite("answers-full")]
    assert _is_partial("answers-full", [_result("R", i, "x") for i in (ids[0], "removed.case")])
    assert not _is_partial("answers-full", [_result("R", i, "x") for i in (*ids, "removed.case")])


@pytest.mark.parametrize(("gate", "regressed", "inconclusive", "code"), [
    (True, False, True, 2), (True, True, True, 1), (True, False, False, 0), (False, True, True, 0)])
def test_judge_gate_exit_codes(gate, regressed, inconclusive, code):
    assert cli._judge_gate_exit(argparse.Namespace(gate=gate), regressed, inconclusive) == code


def test_profiles_are_checked_before_any_run(tmp_path):
    with pytest.raises(SystemExit, match="must differ"):
        cli._resolve_profiles("mock,mock")
    with pytest.raises(SystemExit, match="unknown profile"):
        cli._resolve_profiles("mock,missing.json")
    broken = tmp_path / "broken.json"
    broken.write_text("{")
    with pytest.raises(SystemExit, match="invalid profile"):
        cli._resolve_profile(str(broken))


# --------------------------------------------------------------------------- #
# runner, network guard, usage, worker                                         #
# --------------------------------------------------------------------------- #
def _execute(monkeypatch, run, **scenario):
    monkeypatch.setattr(runner_mod, "get_driver", lambda _n: type("D", (), {"run": staticmethod(run)}))
    return execute_scenario(Scenario(id="s", driver="mock", **scenario))


def test_crash_fails_a_scenario_without_expectations(monkeypatch):
    def crash(*_):
        raise RuntimeError("boom")

    score = _execute(monkeypatch, crash).score
    assert not score.passed and score.gates[-1].name == "driver_error"


def test_swallowed_network_access_fails_the_scenario(monkeypatch):
    def run(*_):
        try:
            socket.create_connection(("192.0.2.1", 80), timeout=1)
        except Exception:
            pass
        return DriverResult(success=True)

    score = _execute(monkeypatch, run).score
    assert not score.passed and "192.0.2.1" in score.gates[-1].detail


def test_guard_blocks_dns_and_datagrams():
    original = socket.getaddrinfo
    blocked = []
    with block_network(blocked=blocked):
        with pytest.raises(NetworkAccessError):
            socket.getaddrinfo("example.com", 80)
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock, pytest.raises(NetworkAccessError):
            sock.sendto(b"x", ("192.0.2.1", 53))
        assert socket.getaddrinfo("127.0.0.1", 80)
    assert blocked == ["example.com", "192.0.2.1"]
    assert socket.getaddrinfo is original


def test_unreported_token_usage_is_not_zero(monkeypatch):
    def run(*_):
        telemetry.emit_llm(provider="ollama", request_model="m")
        return DriverResult(success=True)

    metrics = _execute(monkeypatch, run).metrics
    assert metrics.tokens_in is None and metrics.tokens_out is None


@pytest.mark.parametrize("bad", ["[]", '{"op": "run_scenario", "scenario": {"id": "m", "driver": "mock"}, "seed": "x"}'])
def test_worker_survives_bad_requests(bad):
    out = io.StringIO()
    worker.serve(io.StringIO(bad + '\n{"op": "ping"}\n'), out)
    first, second = (json.loads(line) for line in out.getvalue().splitlines())
    assert first["ok"] is False and second["pong"] is True


def test_worker_output_is_not_garbled_by_prints(monkeypatch):
    def run(*_):
        print("noise")
        return DriverResult(success=True)

    monkeypatch.setattr(runner_mod, "get_driver", lambda _n: type("D", (), {"run": staticmethod(run)}))
    out = io.StringIO()
    monkeypatch.setattr("sys.stdout", out)
    worker.serve(io.StringIO('{"op": "run_scenario", "scenario": {"id": "m", "driver": "mock"}}\n'))
    assert json.loads(out.getvalue())["ok"] is True


# --------------------------------------------------------------------------- #
# run identity, live checks, isolation                                         #
# --------------------------------------------------------------------------- #
def _git(cwd, *args):
    subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@example.com", *args],
                   cwd=cwd, check=True, capture_output=True)


def test_tree_hash_tells_uncommitted_states_apart(tmp_path):
    _git(tmp_path, "init")
    code = tmp_path / "a.py"
    code.write_text("x = 1\n")
    _git(tmp_path, "add", ".")
    _git(tmp_path, "commit", "-m", "init", "--no-gpg-sign")
    code.write_text("x = 2\n")
    first = dirty_tree_hash(str(tmp_path))
    assert first and first == dirty_tree_hash(str(tmp_path))
    (tmp_path / "notes.md").write_text("documentation is not code")
    assert dirty_tree_hash(str(tmp_path)) == first
    (tmp_path / "new.py").write_text("y = 1\n")
    second = dirty_tree_hash(str(tmp_path))
    (tmp_path / "new.py").write_text("y = 2\n")
    assert len({first, second, dirty_tree_hash(str(tmp_path))}) == 3
    assert dirty_tree_hash(str(tmp_path / "missing")) == ""


def test_code_label_includes_the_tree_hash():
    dirty = _manifest("A").model_copy(update={"git_dirty": True, "tree_hash": "0123456789"})
    assert code_label(dirty) == "abc.01234567+dirty"
    assert code_label(dirty.model_copy(update={"tree_hash": ""})) == "abc+dirty"


def test_compare_reports_different_profile_settings():
    other = _manifest("B")
    other.profile = PROFILE.model_copy(update={"params": {"num_ctx": 4096}})
    report = compare_runs(_manifest("A"), [], other, [])
    assert report.warnings == ["profile parameters differ: num_ctx"]
    assert "num_ctx" in to_markdown(report)
    assert compare_runs(_manifest("A"), [], _manifest("B"), []).warnings == []


@pytest.mark.parametrize(("answer", "recall"), [
    ("siehe example.org/154972/x", 0.0), ("Er ist 71 Jahre alt.", 1.0), ("71", 1.0), ("1971", 0.0)])
def test_plain_number_keywords_match_whole_numbers(answer, recall):
    assert answer_checks(answer, [["71", "72"]], [])["keyword_recall"] == recall


def test_number_keywords_with_separators_stay_prefixes():
    assert answer_checks("1,54 Mio. Einwohner", [["1,5"]], ["5"])["keyword_recall"] == 1.0
    assert answer_checks("am 15. Mai", None, ["5"])["forbidden_found"] == []


def test_session_trace_covers_only_the_scored_turn(monkeypatch):
    def run(*_):
        for turn, tool in enumerate(("web_search", "read_page"), 1):
            telemetry.emit("session.turn", **{"arena.turn": turn})
            with telemetry.tool_span(tool):
                pass
        return DriverResult(success=True)

    result = _execute(monkeypatch, run)
    assert result.structured_output["tool_trace"] == ["read_page"]
    assert result.metrics.tool_calls == 2


def test_rag_tool_scenario_never_opens_the_users_index(monkeypatch, tmp_path):
    seen = {}

    class Registry:
        def __init__(self, rag_enabled, config):
            seen["dir"] = config["paths"]["embeddings_dir"]

        def add_documents_to_rag(self, texts):
            seen["docs"] = texts
            return True

        def get_tools(self):
            return [SimpleNamespace(name="rag_search", func=lambda _q: "hit")]

        def close(self):
            seen["closed"] = True

    monkeypatch.setattr("tools.tool_registry.ToolRegistry", Registry)
    result = ToolDriver().run({"op": "invoke_tool", "tool": "rag_search", "input": "q", "rag_documents": ["d"]},
                              DriverContext(workdir=tmp_path))
    assert result.success
    assert seen == {"dir": str(tmp_path / "embeddings"), "docs": ["d"], "closed": True}


def test_checked_in_eval_cases_match_their_generator():
    for case in build_answers_full.ALL:
        expected = {k: v for k, v in case.items() if k != "capability" or v is not None}
        stored = json.loads((build_answers_full.CASES / f"{case['id']}.json").read_text(encoding="utf-8"))
        assert stored == expected, case["id"]


# --------------------------------------------------------------------------- #
# long runs                                                                    #
# --------------------------------------------------------------------------- #
def _interrupt_third_scenario(monkeypatch):
    calls = []

    def run(*_):
        calls.append(1)
        if len(calls) == 3:
            raise KeyboardInterrupt
        return DriverResult(success=True, raw_output="x")

    monkeypatch.setattr(runner_mod, "get_driver", lambda _n: type("D", (), {"run": staticmethod(run)}))


def test_interrupted_run_keeps_finished_scenarios(monkeypatch, tmp_path, capsys):
    _interrupt_third_scenario(monkeypatch)
    assert cli.main(["--root", str(tmp_path), "run", "--suite", "smoke", "--profile", "mock"]) == 130
    store = ArenaStore(tmp_path)
    (run_id,) = store.list_runs()
    manifest, results = store.read_run(run_id)
    assert len(results) == 2 and run_id in capsys.readouterr().err
    assert store.find_incomplete() == []
    full = [s.model_dump() for s in resolve_suite("smoke")]
    assert manifest.scenario_set_hash != content_hash(full)


def test_interrupted_run_without_store_writes_nothing(monkeypatch, tmp_path):
    _interrupt_third_scenario(monkeypatch)
    argv = ["--root", str(tmp_path), "run", "--suite", "smoke", "--profile", "mock", "--no-store"]
    assert cli.main(argv) == 130
    assert ArenaStore(tmp_path).list_runs() == []


def test_run_can_be_limited_to_areas(tmp_path, capsys):
    argv = ["--root", str(tmp_path), "run", "--suite", "smoke", "--profile", "mock", "--json",
            "--area", "caching", "--repeats", "2"]
    assert cli.main(argv) == 0
    assert json.loads(capsys.readouterr().out)["scenario_count"] == 2


def test_changed_question_is_not_compared_with_the_old_answer():
    old = _result("A", "s1", "GOOD")
    old.structured_output["query"] = "another question"
    rep = _compare([old, _result("A", "s2", "x")], [_result("B", "s1", "bad"), _result("B", "s2", "y")], _judge())
    assert [s.scenario_id for s in rep.scenarios] == ["s2"]
    assert any("question changed" in w and "s1" in w for w in rep.warnings)


def test_report_names_newly_failing_gates():
    after = _result("B", "s1", "y")
    after.score.passed = False
    rep = _compare([_result("A", "s1", "x")], [after], _judge())
    assert newly_failing(rep) == ["s1"]
    assert "Hard gates newly failing:** s1" in judging.to_markdown(rep)


def test_eval_history_skips_unreadable_reports(tmp_path, capsys):
    (tmp_path / "judgements").mkdir()
    (tmp_path / "judgements" / "a.json").write_text("[]")
    (tmp_path / "judgements" / "b.json").write_text('{"after_run_id": "GONE"}')
    assert cli.main(["--root", str(tmp_path), "evals"]) == 0
    assert "no judgements" in capsys.readouterr().out


def test_progress_names_the_failed_checks():
    result = _result("R", "s1", "x")
    result.score = ScenarioScore(passed=False, gates=[GateResult(name="timeout", passed=False)])
    lines = []
    runner_mod.progress_logger(lines.append)(1, 2, result)
    assert "FAIL s1" in lines[0] and "(timeout)" in lines[0]
    result.metrics.error = "NameError: x"
    runner_mod.progress_logger(lines.append)(1, 2, result)
    assert "(NameError: x)" in lines[1]


def test_failure_notice_is_no_answer():
    from core.agent.constants import LLM_FAILURE_ANSWER

    failed = _answer_result(LLM_FAILURE_ANSWER, "q", {}, "h")
    assert not failed.success and failed.error
    assert _answer_result("Paris", "q", {}, "h").success
