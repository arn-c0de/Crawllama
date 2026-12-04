"""Autonomous eval loop: tool trace + gates, rubric v3, Claude backends, cache,
baseline registry, `arena eval`, and the live_session / live_api drivers (offline)."""

import json
import os
import stat
import sys

import pytest

from arena.drivers import live as live_mod
from arena.drivers.base import DriverContext
from arena.eval import BaselineRegistry, EvalOptions, run_eval
from arena.events import EventCollector
from arena.judging import judge_runs, redact_for_judge, to_markdown
from arena.loader import load_all_scenarios, resolve_suite
from arena.runner import tool_trace
from arena.schema import (
    Expectation,
    MetricBundle,
    Profile,
    RunManifest,
    RunResult,
    RunSummary,
    Scenario,
    ScenarioScore,
    ToolsExpect,
)
from arena.scoring.backends import (
    JudgeBackendError,
    JudgeStats,
    cached_completion,
    claude_cli_completion,
)
from arena.scoring.judge import Judge
from arena.scoring.rules import score_scenario
from arena.store import ArenaStore
from core import telemetry

PROFILE = Profile(id="p", provider="ollama", model="qwen3:4b")


# --------------------------------------------------------------------------- #
# tool trace and gates                                                         #
# --------------------------------------------------------------------------- #
def test_tool_span_records_trace_in_call_order():
    with EventCollector("s") as col:
        telemetry.emit("tool.selected", **{"gen_ai.tool.name": "web_search"})
        with telemetry.tool_span("web_search", "q"):
            pass
        with telemetry.tool_span("osint.ip", "ip:8.8.8.8"):
            pass
    assert tool_trace(col.events) == ["web_search", "osint.ip"]
    started = [e for e in col.events if e.name == "tool.started"]
    assert "ip:8.8.8.8" not in json.dumps([e.attributes for e in started])  # digest only


def test_tool_span_is_noop_without_sink():
    with telemetry.tool_span("web_search", "q") as attrs:
        assert attrs == {}


def _score(tools: ToolsExpect, trace):
    sc = Scenario(id="x", driver="live_agent", expect=Expectation(tools=tools))
    return score_scenario(sc, MetricBundle(success=True), "", {"tool_trace": trace})


def test_tool_gates():
    assert _score(ToolsExpect(must_use=["wiki_lookup"]), ["wiki_lookup"]).passed
    assert not _score(ToolsExpect(must_use=["wiki_lookup"]), ["web_search"]).passed
    assert _score(ToolsExpect(any_of=["web_search", "osint.advanced_search"]), ["osint.advanced_search"]).passed
    assert not _score(ToolsExpect(must_not_use=["web_search"]), ["web_search"]).passed
    assert _score(ToolsExpect(none=True), []).passed
    assert not _score(ToolsExpect(none=True), ["web_search"]).passed
    assert not _score(ToolsExpect(max_calls=1), ["web_search", "web_search"]).passed


# --------------------------------------------------------------------------- #
# rubric v3                                                                    #
# --------------------------------------------------------------------------- #
def test_pointwise_v3_weights_criteria_and_caps_hallucination():
    reply = {"criteria": {"correctness": 1.0, "completeness": 1.0, "sources": 1.0, "tool_use": 1.0,
                          "language": 1.0}, "hallucination": False, "score": 0.1, "rationale": "fine"}
    r = Judge(lambda p: json.dumps(reply)).pointwise("q", "a", "ref", tool_trace=["web_search"])
    assert r.score == pytest.approx(1.0) and r.criteria["correctness"] == 1.0

    reply["hallucination"] = True
    r = Judge(lambda p: json.dumps(reply)).pointwise("q", "a")
    assert r.score == pytest.approx(0.2) and r.hallucination


def test_pointwise_prompt_carries_tool_trace_and_reference():
    seen = []
    Judge(lambda p: seen.append(p) or '{"score": 0.5}').pointwise("q", "a", "the ref", tool_trace=[])
    assert "Tools the assistant called, in order: none" in seen[0] and "the ref" in seen[0]


# --------------------------------------------------------------------------- #
# backends                                                                     #
# --------------------------------------------------------------------------- #
def _fake_claude(tmp_path, payload: dict, code: int = 0):
    exe = tmp_path / "claude"
    exe.write_text(
        f"#!{sys.executable}\n"
        "import json, sys, os\n"
        "prompt = sys.stdin.read()\n"
        "open(os.environ['FAKE_LOG'], 'w').write(json.dumps({'argv': sys.argv[1:], 'prompt': prompt, "
        "'cwd': os.getcwd()}))\n"
        f"print(json.dumps({payload!r}))\n"
        f"sys.exit({code})\n"
    )
    exe.chmod(exe.stat().st_mode | stat.S_IEXEC)
    return exe


def test_claude_cli_backend_runs_tool_less_and_counts_cost(tmp_path, monkeypatch):
    log = tmp_path / "log.json"
    monkeypatch.setenv("FAKE_LOG", str(log))
    exe = _fake_claude(tmp_path, {"type": "result", "result": '{"score": 0.9}', "is_error": False,
                                  "total_cost_usd": 0.01, "usage": {"input_tokens": 10, "output_tokens": 5}})
    stats = JudgeStats()
    out = claude_cli_completion("claude-haiku-5-5", binary=str(exe), stats=stats)("PROMPT")
    assert out == '{"score": 0.9}'
    seen = json.loads(log.read_text())
    assert seen["prompt"] == "PROMPT"
    argv = seen["argv"]
    assert argv[argv.index("--model") + 1] == "claude-haiku-5-5"
    assert argv[argv.index("--tools") + 1] == ""
    assert "--no-session-persistence" in argv and "--strict-mcp-config" in argv
    assert seen["cwd"] != os.getcwd()  # temp dir: no project CLAUDE.md
    assert stats.as_dict()["calls"] == 1 and stats.as_dict()["cost_usd"] == 0.01


def test_claude_cli_backend_surfaces_errors(tmp_path, monkeypatch):
    monkeypatch.setenv("FAKE_LOG", str(tmp_path / "log.json"))
    exe = _fake_claude(tmp_path, {"type": "result", "is_error": True, "result": "Not logged in"})
    with pytest.raises(JudgeBackendError, match="Not logged in"):
        claude_cli_completion(binary=str(exe))("x")
    with pytest.raises(JudgeBackendError, match="not found"):
        claude_cli_completion(binary="definitely-not-a-binary-xyz")


def test_cache_only_stores_json_replies(tmp_path):
    calls = []
    replies = iter(["no json here", '{"score": 1}', "never"])

    def complete(prompt):
        calls.append(prompt)
        return next(replies)

    stats = JudgeStats()
    cached = cached_completion(complete, tmp_path / "c", model="m", stats=stats)
    assert cached("p") == "no json here"   # not cached
    assert cached("p") == '{"score": 1}'   # cached now
    assert cached("p") == '{"score": 1}'
    assert len(calls) == 2 and stats.cached == 1


# --------------------------------------------------------------------------- #
# judging: redaction, no-baseline mode, categories, volatile                   #
# --------------------------------------------------------------------------- #
def test_redaction_masks_identity_data_but_keeps_ips_and_numbers():
    text = "Mail bob@corp.de, Tel +49 30 1234567, key sk-ant-api03-abcdefghijklmnopqrstu, IP 8.8.8.8, 86400 s"
    out = redact_for_judge(text)
    assert "bob@corp.de" not in out and "+49 30" not in out and "sk-ant" not in out
    assert "8.8.8.8" in out and "86400" in out


def _manifest(run_id, suite="answers-full"):
    return RunManifest(run_id=run_id, created_at="2026-12-04T00:00:00Z", git_sha="abc", git_dirty=False,
                       config_hash="c", profile=PROFILE, suite_id=suite, scenario_set_hash="s", seed=0)


def _result(run_id, sid, answer, trace=None, passed=True):
    so = {"query": f"Q {sid}", "reference": "ref"}
    if trace is not None:
        so["tool_trace"] = trace
    return RunResult(run_id=run_id, scenario_id=sid, driver="live_agent", raw_output=answer,
                     structured_output=so, metrics=MetricBundle(success=True, latency_ms=2000.0),
                     score=ScenarioScore(passed=passed))


def _judge():
    """GOOD beats anything; pointwise = 0.9 for GOOD, 0.3 otherwise."""
    def complete(prompt):
        if "Response 1:" in prompt:
            first = prompt.split("Response 1:")[1].split("Response 2:")[0]
            second = prompt.split("Response 2:")[1]
            g1, g2 = "GOOD" in first, "GOOD" in second
            return json.dumps({"winner": "tie" if g1 == g2 else ("first" if g1 else "second")})
        answer = prompt.split("Answer:")[1].split("Rate each")[0]
        return json.dumps({"score": 0.9 if "GOOD" in answer else 0.3})
    return Judge(complete, model="fake")


def test_judge_without_baseline_grades_pointwise_by_category():
    after = [_result("B", "s1", "GOOD"), _result("B", "s2", "bad")]
    rep = judge_runs(None, None, _manifest("B"), after, _judge(), categories={"s1": "web", "s2": "traps"})
    assert rep.before_run_id == "" and not rep.regression
    assert rep.mean_score_after == pytest.approx(0.6)
    assert rep.categories["web"]["mean_after"] == pytest.approx(0.9)
    assert rep.categories["traps"]["mean_after"] == pytest.approx(0.3)
    md = to_markdown(rep)
    assert "no baseline" in md and "Weakest answers" in md


def test_volatile_scenarios_excluded_from_pointwise_mean():
    before = [_result("A", "s1", "bad"), _result("A", "news", "GOOD")]
    after = [_result("B", "s1", "bad"), _result("B", "news", "bad")]
    rep = judge_runs(_manifest("A"), before, _manifest("B"), after, _judge(), categories={},
                     volatile={"news"})
    assert rep.loss == 1  # pairwise still counts it
    assert rep.mean_score_before == pytest.approx(0.3) and rep.mean_score_after == pytest.approx(0.3)


def test_parallel_workers_give_same_result():
    before = [_result("A", f"s{i}", "GOOD" if i % 2 else "bad") for i in range(6)]
    after = [_result("B", f"s{i}", "bad" if i % 2 else "GOOD") for i in range(6)]
    seq = judge_runs(_manifest("A"), before, _manifest("B"), after, _judge(), categories={})
    par = judge_runs(_manifest("A"), before, _manifest("B"), after, _judge(), categories={}, workers=4)
    assert [s.verdict for s in seq.scenarios] == [s.verdict for s in par.scenarios]


def test_cloud_judge_sees_redacted_answers():
    seen = []
    judge = Judge(lambda p: seen.append(p) or '{"score": 0.5, "winner": "tie"}')
    after = [_result("B", "s1", "Kontakt: alice@example.org")]
    judge_runs(None, None, _manifest("B"), after, judge, categories={}, redact=True)
    assert seen and all("alice@example.org" not in p for p in seen)


# --------------------------------------------------------------------------- #
# baseline registry + eval pipeline                                            #
# --------------------------------------------------------------------------- #
def _store_run(store, run_id, answers, suite="answers-full"):
    results = [_result(run_id, sid, a) for sid, a in answers.items()]
    summary = RunSummary(run_id=run_id, created_at="2026-12-04T00:00:00Z", git_sha="abc", git_dirty=False,
                         profile_id=PROFILE.id, provider=PROFILE.provider, model=PROFILE.model, suite_id=suite,
                         scenario_count=len(results), passed=len(results), failed=0)
    store.write_run(_manifest(run_id, suite), results, summary)


def test_eval_first_run_becomes_baseline_then_regression_blocks_promotion(tmp_path):
    store = ArenaStore(tmp_path)
    _store_run(store, "R1", {"s1": "GOOD", "s2": "GOOD", "s3": "GOOD"})
    out = run_eval(PROFILE, EvalOptions(run_id="R1", workers=1), store, log=lambda m: None, judge=_judge())
    assert out.promoted and out.baseline_id is None
    assert BaselineRegistry(store).get("answers-full", "p") == "R1"
    assert out.report_md.exists() and (tmp_path / "latest-eval.md").exists()

    _store_run(store, "R2", {"s1": "bad", "s2": "bad", "s3": "GOOD"})
    out = run_eval(PROFILE, EvalOptions(run_id="R2", promote=True, workers=1), store,
                   log=lambda m: None, judge=_judge())
    assert out.baseline_id == "R1" and out.regression and not out.promoted
    assert BaselineRegistry(store).get("answers-full", "p") == "R1"
    assert "## Got worse" in out.report_md.read_text()

    _store_run(store, "R3", {"s1": "GOOD", "s2": "GOOD", "s3": "GOOD"})
    out = run_eval(PROFILE, EvalOptions(run_id="R3", promote=True, workers=1), store,
                   log=lambda m: None, judge=_judge())
    assert out.promoted and BaselineRegistry(store).get("answers-full", "p") == "R3"


def test_partial_runs_are_never_promoted(tmp_path):
    store = ArenaStore(tmp_path)
    _store_run(store, "R1", {"s1": "GOOD"})
    out = run_eval(PROFILE, EvalOptions(run_id="R1", areas={"web"}, promote=True, workers=1), store,
                   log=lambda m: None, judge=_judge())
    assert not out.promoted and BaselineRegistry(store).get("answers-full", "p") is None


def test_partial_run_judged_later_is_not_auto_promoted(tmp_path):
    # a run made with --area, judged afterwards via --run (opts.areas unset)
    store = ArenaStore(tmp_path)
    some_id = resolve_suite("answers-full")[0].id
    _store_run(store, "R1", {some_id: "GOOD"})
    out = run_eval(PROFILE, EvalOptions(run_id="R1", workers=1), store, log=lambda m: None, judge=_judge())
    assert not out.promoted and BaselineRegistry(store).get("answers-full", "p") is None


def test_pointwise_quoted_false_is_not_a_hallucination():
    judge = Judge(lambda p: '{"score": 0.9, "hallucination": "false", "rationale": "ok"}')
    res = judge.pointwise("q", "a")
    assert not res.failed and not res.hallucination and res.score == pytest.approx(0.9)


def test_pointwise_uses_criteria_when_overall_score_missing():
    judge = Judge(lambda p: '{"criteria": {"correctness": 1.0, "completeness": 1.0, "sources": 1.0, '
                            '"tool_use": 1.0, "language": 1.0}, "hallucination": false}')
    res = judge.pointwise("q", "a")
    assert not res.failed and res.score == pytest.approx(1.0)


# --------------------------------------------------------------------------- #
# scenario catalog                                                             #
# --------------------------------------------------------------------------- #
def test_full_suite_covers_every_area_with_references():
    scenarios = resolve_suite("answers-full")
    areas = {s.category for s in scenarios}
    assert {"knowledge", "traps", "web", "wiki", "multihop", "rag", "osint_net", "osint_identity",
            "safety", "session", "api"} <= areas
    assert all(s.input.get("reference") for s in scenarios)
    assert {s.driver for s in scenarios} == {"live_agent", "live_session", "live_api"}
    quick = resolve_suite("answers-quick")
    assert {s.category for s in quick} == areas and len(quick) == len(areas)


def test_osint_cases_use_placeholder_identities_only():
    cases = load_all_scenarios()
    for sid, sc in cases.items():
        if sc.category == "osint_identity":
            q = sc.input["query"]
            assert "example" in q or "+49 30 12345678" in q or "+49 123" in q or "octocat" in q, sid


# --------------------------------------------------------------------------- #
# live_session / live_api drivers (agents stubbed)                             #
# --------------------------------------------------------------------------- #
@pytest.fixture
def stub_agents(monkeypatch):
    asked = []

    class App:
        @staticmethod
        def _route_query(agent, processor, query):
            asked.append(query)
            return {"answer": f"answer to {query} (5 Haustiere)", "strategy": {"complexity": "low"},
                    "metadata": {"attempts": 1}}

    monkeypatch.setattr(live_mod, "_build_agents", lambda config, web: (App, object(), None, None))
    monkeypatch.setattr(live_mod, "_load_base_config", lambda: {"llm": {}})
    return asked


def test_live_session_runs_turns_in_order_and_scores_last(tmp_path, stub_agents):
    res = live_mod.LiveSessionDriver().run(
        {"turns": [{"query": "Ich habe 3 Katzen"}, {"query": "Wie viele Tiere?"}], "keywords": [["5"]],
         "reference": "5"},
        DriverContext(workdir=tmp_path, profile=PROFILE))
    assert stub_agents == ["Ich habe 3 Katzen", "Wie viele Tiere?"]
    assert res.structured_output["query"] == "Wie viele Tiere?"
    assert "Ich habe 3 Katzen" in res.structured_output["history"]
    assert res.extra_metrics["keyword_recall"] == 1.0


def test_live_drivers_never_touch_the_global_memory_store(tmp_path, stub_agents):
    from core.memory import store as memory_module

    before = memory_module._memory_store
    seen = []

    class App:
        @staticmethod
        def _route_query(agent, processor, query):
            seen.append(memory_module.get_memory_store().memory_file)
            return {"answer": "ok"}

    live_mod._build_agents = lambda config, web: (App, object(), None, None)  # restored by monkeypatch fixture
    live_mod.LiveAgentDriver().run({"query": "x"}, DriverContext(workdir=tmp_path, profile=PROFILE))
    assert str(seen[0]).startswith(str(tmp_path))
    assert memory_module._memory_store is before


def test_live_api_calls_endpoint_with_live_agents(tmp_path, monkeypatch):
    class Agent:
        session = None

        def query(self, q, use_tools=True):
            return f"API: {q} -> Paris"

    monkeypatch.setattr(live_mod, "_build_agents", lambda config, web: (None, Agent(), None, None))
    monkeypatch.setattr(live_mod, "_load_base_config", lambda: {"llm": {}})
    res = live_mod.LiveApiDriver().run(
        {"requests": [{"method": "POST", "path": "/query", "json": {"query": "Hauptstadt Frankreich?",
                                                                     "use_tools": False}}],
         "keywords": [["paris"]]},
        DriverContext(workdir=tmp_path, profile=PROFILE))
    assert res.success, res.error
    assert res.raw_output.endswith("Paris") and res.structured_output["query"] == "Hauptstadt Frankreich?"
    assert res.structured_output["http"] == ["POST /query -> 200"]
