"""Scenario timeout, model seed, context utilisation and cost."""
import signal
import time

import pytest

from arena import runner as runner_mod
from arena.deadline import ScenarioTimeout, deadline
from arena.drivers.base import DriverContext, DriverResult
from arena.drivers.live import build_live_config
from arena.runner import ArenaRunner
from arena.schema import Profile, Scenario
from core import telemetry

PROFILE = Profile(id="p", provider="ollama", model="qwen3:4b", params={
    "seed": 7, "num_ctx": 1000, "usd_per_mtok_in": 2.0, "usd_per_mtok_out": 10.0})
needs_timer = pytest.mark.skipif(not hasattr(signal, "setitimer"), reason="needs POSIX timers")


def _run(monkeypatch, tmp_path, run, **scenario):
    driver = type("FakeDriver", (), {"run": staticmethod(run)})
    monkeypatch.setattr(runner_mod, "get_driver", lambda _name: driver)
    spec = Scenario(id="s", driver="tool", fixture_mode="live", input={"query": "q"}, **scenario)
    return ArenaRunner.__new__(ArenaRunner)._run_one("run", spec, 0, tmp_path, 0, PROFILE)


@needs_timer
def test_slow_scenario_is_interrupted_and_fails(monkeypatch, tmp_path):
    def slow(*_):
        try:
            time.sleep(20)
        except Exception:  # agent code that catches everything must not hide the timeout
            pass
        return DriverResult(success=True)

    started = time.monotonic()
    # expecting a failure must not turn a timeout into a pass
    result = _run(monkeypatch, tmp_path, slow, timeout_s=1, expect={"hard": {"success": False}})
    assert time.monotonic() - started < 10
    assert not result.score.passed
    assert "timeout" in result.metrics.error
    assert result.structured_output["query"] == "q"


@needs_timer
def test_deadline_restores_an_outer_timer():
    before = signal.getitimer(signal.ITIMER_REAL)[0]  # pytest-timeout may run its own
    with pytest.raises(ScenarioTimeout), deadline(0.2):
        with deadline(30):
            pass
        time.sleep(5)
    after = signal.getitimer(signal.ITIMER_REAL)[0]
    assert after == 0 if before == 0 else before - 5 < after < before


def test_utilisation_and_cost_are_measured(monkeypatch, tmp_path):
    def run(*_):
        for tokens in ((100, 50), (400, 100)):
            telemetry.emit_llm(
                provider="ollama", request_model="m", input_tokens=tokens[0], output_tokens=tokens[1])
        return DriverResult(success=True, context_window=1000)

    metrics = _run(monkeypatch, tmp_path, run).metrics
    assert metrics.context_utilisation == pytest.approx(0.5)
    assert metrics.cost_usd == pytest.approx((500 * 2 + 150 * 10) / 1_000_000)


def test_seed_reaches_the_model_and_varies_per_repeat(tmp_path):
    from core.cloud_llm_client import create_llm_client_from_config

    first, hash_first = build_live_config(DriverContext(workdir=tmp_path, profile=PROFILE), {})
    second, hash_second = build_live_config(DriverContext(workdir=tmp_path, profile=PROFILE, repeat=1), {})
    assert hash_first == hash_second
    assert create_llm_client_from_config(first["llm"])._build_options()["seed"] == 7
    assert create_llm_client_from_config(second["llm"])._build_options()["seed"] == 8
    assert "seed" not in create_llm_client_from_config({"provider": "ollama"})._build_options()
