"""live_agent driver helpers, run-level judging and the judge backend (offline)."""

import json
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from unittest.mock import Mock, call

import pytest

from arena.drivers.base import DriverContext
from arena.drivers.live import answer_checks, build_live_config
from arena.judging import _judge_one, judge_runs, to_markdown
from arena.loader import resolve_suite
from arena.schema import MetricBundle, Profile, RunManifest, RunResult, ScenarioScore
from arena.scoring.backends import JudgeBackendError, openai_compat_completion
from arena.scoring.judge import Judge, PointwiseResult

PROFILE = Profile(id="p", provider="ollama", model="llama3.1:8b",
                  params={"temperature": 0.0, "num_ctx": 16384, "max_tokens": 4096},
                  config_overrides={"search": {"max_results": 5}})


# --------------------------------------------------------------------------- #
# answer checks                                                                #
# --------------------------------------------------------------------------- #
def test_keyword_groups_are_case_insensitive_alternatives():
    c = answer_checks("Er kommt um 17.05 Uhr in CANBERRA an.", [["17:05", "17.05"], "canberra", ["pretoria"]], [])
    assert c["keyword_recall"] == pytest.approx(2 / 3)
    assert c["missed_keywords"] == ["pretoria"]


def test_forbidden_strings_detected_case_insensitively():
    c = answer_checks("Antwort...\n**Memory Store:** leer", [], ["memory store", "nobelpreis 2008"])
    assert c["forbidden_found"] == ["memory store"]
    assert c["keyword_recall"] == 1.0  # no keyword groups -> nothing to miss


# --------------------------------------------------------------------------- #
# config building                                                              #
# --------------------------------------------------------------------------- #
def test_live_config_applies_profile_and_isolates_state(tmp_path):
    base = {"llm": {"model": "other", "max_tokens": 18000}, "cache": {"enabled": True},
            "search": {"max_results": 25, "region": "de-de"}}
    cfg, h = build_live_config(DriverContext(workdir=tmp_path, profile=PROFILE), base)
    assert cfg["llm"] == {"model": "llama3.1:8b", "provider": "ollama", "max_tokens": 4096,
                          "temperature": 0.0, "context_window": 16384}
    assert cfg["search"] == {"max_results": 5, "region": "de-de"}  # deep merge
    assert cfg["cache"]["enabled"] is False
    assert cfg["paths"]["session_file"].startswith(str(tmp_path))
    assert cfg["memory"]["file_path"].startswith(str(tmp_path))
    assert base["llm"]["model"] == "other"  # base not mutated


def test_behaviour_hash_ignores_workdir(tmp_path):
    base = {"llm": {}}
    _, h1 = build_live_config(DriverContext(workdir=tmp_path / "a", profile=PROFILE), base)
    _, h2 = build_live_config(DriverContext(workdir=tmp_path / "b", profile=PROFILE), base)
    assert h1 == h2


def test_behaviour_hash_ignores_model_but_not_params(tmp_path):
    ctx = DriverContext(workdir=tmp_path, profile=PROFILE)
    other_model = DriverContext(workdir=tmp_path, profile=PROFILE.model_copy(update={"model": "qwen3:4b"}))
    other_temp = DriverContext(workdir=tmp_path, profile=PROFILE.model_copy(
        update={"params": {**PROFILE.params, "temperature": 0.7}}))
    h = build_live_config(ctx, {})[1]
    assert build_live_config(other_model, {})[1] == h
    assert build_live_config(other_temp, {})[1] != h


def test_live_driver_refuses_mock_profile(tmp_path):
    with pytest.raises(ValueError, match="real profile"):
        build_live_config(DriverContext(workdir=tmp_path, profile=Profile(id="mock")), {})


def test_answers_suite_uses_only_live_driver():
    scenarios = resolve_suite("answers")
    assert scenarios
    assert {s.driver for s in scenarios} == {"live_agent"}
    assert {s.fixture_mode for s in scenarios} == {"live"}
    assert all(s.input.get("query") for s in scenarios)


# --------------------------------------------------------------------------- #
# run-level judging                                                            #
# --------------------------------------------------------------------------- #
def _manifest(run_id, sha="aaa"):
    return RunManifest(run_id=run_id, created_at="2026-11-13T00:00:00Z", git_sha=sha, git_dirty=False,
                       config_hash="c", profile=PROFILE, suite_id="answers", scenario_set_hash="s", seed=0)


def _result(run_id, sid, answer, recall=1.0, cfg="h1"):
    return RunResult(run_id=run_id, scenario_id=sid, driver="live_agent", raw_output=answer,
                     structured_output={"query": f"Q {sid}", "reference": "ref", "effective_config_hash": cfg},
                     metrics=MetricBundle(success=True, latency_ms=1000.0, final_complexity="low",
                                          extra={"keyword_recall": recall}),
                     score=ScenarioScore(passed=True))


def _content_judge():
    """Prefers the answer containing GOOD; scores GOOD=0.9, else 0.3. Position-neutral."""
    def complete(prompt):
        if "Response 1:" in prompt:
            first = prompt.split("Response 1:")[1].split("Response 2:")[0]
            second = prompt.split("Response 2:")[1]
            if ("GOOD" in first) == ("GOOD" in second):
                return '{"winner": "tie", "rationale": "same"}'
            return json.dumps({"winner": "first" if "GOOD" in first else "second", "rationale": "has GOOD"})
        answer = prompt.split("Answer:")[1]
        return '{"score": 0.9}' if "GOOD" in answer else '{"score": 0.3}'
    return Judge(complete, model="fake")


@pytest.mark.parametrize("pointwise", [True, False])
@pytest.mark.parametrize(("before", "after", "expected"), [
    (None, "GOOD", "tie"), (None, " ", "tie"),
    (" ", " ", "tie"), (" ", "GOOD", "after_better"),
    ("ok", " ", "before_better"), ("ok", "GOOD", "after_better"),
])
def test_judge_call_order_and_missing_answers(before, after, expected, pointwise):
    b = _result("A", "s", before) if before is not None else None
    a = _result("B", "s", after)
    if b:
        b.structured_output["tool_trace"] = ["before"]
    a.structured_output["tool_trace"] = ["after"]
    judge = Mock(wraps=_content_judge())
    result = _judge_one(b, a, judge, category="test", pointwise=pointwise, redact=False)
    assert result.verdict == expected
    assert result.score_after == ((0.9 if after.strip() else 0.0) if pointwise else None)
    assert result.score_before == ((0.3 if before.strip() else 0.0) if pointwise and b else None)
    assert ("no answer" in result.rationale_after) == (not after.strip())
    calls = []
    if b and before.strip() and after.strip():
        calls.append(call.pairwise_blind("Q s", before, after, "ref"))
    if pointwise and after.strip():
        calls.append(call.pointwise("Q s", after, "ref", tool_trace=["after"]))
    if pointwise and b and before.strip():
        calls.append(call.pointwise("Q s", before, "ref", tool_trace=["before"]))
    assert judge.method_calls == calls


def test_crashed_scenario_and_failed_judge_are_distinct():
    b = _result("A", "s", "valid")
    a = _result("B", "s", "partial")
    a.metrics.success = False
    judge = Mock()
    judge.pointwise.return_value = PointwiseResult(failed=True)
    result = _judge_one(b, a, judge, category="test", pointwise=True, redact=False)
    assert result.score_before is None
    assert result.score_after == 0.0
    assert result.verdict == "before_better"
    judge.pairwise_blind.assert_not_called()
    judge.pointwise.assert_called_once_with("Q s", "valid", "ref", tool_trace=None)


def test_judge_runs_counts_wins_losses_and_flags_regression():
    before = [_result("A", "s1", "GOOD"), _result("A", "s2", "GOOD"), _result("A", "s3", "meh")]
    after = [_result("B", "s1", "bad"), _result("B", "s2", "bad"), _result("B", "s3", "GOOD")]
    rep = judge_runs(_manifest("A"), before, _manifest("B"), after, _content_judge(), min_margin=1)
    assert (rep.win, rep.tie, rep.loss) == (1, 0, 2)
    assert rep.regression is True
    assert {s.scenario_id: s.verdict for s in rep.scenarios} == {
        "s1": "before_better", "s2": "before_better", "s3": "after_better"}
    md = to_markdown(rep)
    assert "REGRESSION" in md and "## Got worse" in md and "## By area" in md


def test_single_net_loss_is_below_default_margin():
    """A/A noise on live-web scenarios: one flip must not trip the gate."""
    before = [_result("A", "s1", "GOOD"), _result("A", "s2", "same")]
    after = [_result("B", "s1", "bad"), _result("B", "s2", "same")]
    rep = judge_runs(_manifest("A"), before, _manifest("B"), after, _content_judge(), pointwise=False)
    assert (rep.win, rep.loss) == (0, 1) and not rep.regression


def test_judge_runs_identical_answers_are_ties_without_regression():
    before = [_result("A", f"s{i}", "same") for i in range(3)]
    after = [_result("B", f"s{i}", "same") for i in range(3)]
    rep = judge_runs(_manifest("A"), before, _manifest("B"), after, _content_judge())
    assert rep.tie == 3 and not rep.regression
    assert rep.score_delta_ci == (0.0, 0.0)


def test_judge_runs_reports_position_bias_as_unsure():
    rep = judge_runs(_manifest("A"), [_result("A", "s1", "x")], _manifest("B"), [_result("B", "s1", "y")],
                     Judge(lambda p: '{"winner": "first", "score": 0.5}'))
    assert rep.scenarios[0].verdict == "unsure" and rep.unsure == 1


def test_judge_runs_warns_on_config_drift_and_skips_non_live_results():
    before = [_result("A", "s1", "x", cfg="h1"),
              RunResult(run_id="A", scenario_id="mock", driver="mock", metrics=MetricBundle(),
                        score=ScenarioScore(passed=True))]
    after = [_result("B", "s1", "x", cfg="h2"),
             RunResult(run_id="B", scenario_id="mock", driver="mock", metrics=MetricBundle(),
                       score=ScenarioScore(passed=True))]
    rep = judge_runs(_manifest("A"), before, _manifest("B"), after, _content_judge(), pointwise=False)
    assert [s.scenario_id for s in rep.scenarios] == ["s1"]
    assert any("config differs" in w for w in rep.warnings)


# --------------------------------------------------------------------------- #
# OpenAI-compatible backend                                                    #
# --------------------------------------------------------------------------- #
class _Handler(BaseHTTPRequestHandler):
    seen: list = []

    def do_POST(self):  # noqa: N802
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        _Handler.seen.append((self.path, body))
        payload = json.dumps({"choices": [{"message": {"content": '{"score": 0.7}'}}]}).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.end_headers()
        self.wfile.write(payload)

    def log_message(self, *args):
        pass


def test_openai_compat_backend_roundtrip():
    server = HTTPServer(("127.0.0.1", 0), _Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        complete = openai_compat_completion(f"http://127.0.0.1:{server.server_port}/v1", model="m")
        assert complete("hi") == '{"score": 0.7}'
        path, body = _Handler.seen[-1]
        assert path == "/v1/chat/completions"
        assert body["temperature"] == 0 and body["chat_template_kwargs"] == {"enable_thinking": False}
    finally:
        server.shutdown()
        server.server_close()


def test_openai_compat_backend_unreachable_raises():
    complete = openai_compat_completion("http://127.0.0.1:9/v1", timeout=2)
    with pytest.raises(JudgeBackendError):
        complete("hi")


def test_openai_compat_backend_rejects_non_http():
    with pytest.raises(ValueError):
        openai_compat_completion(str(Path("/etc/passwd")))
