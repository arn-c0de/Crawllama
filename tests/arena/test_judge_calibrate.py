"""``arena judge-calibrate``: sample file, labelling, result and gate warning (offline)."""
import json

import pytest

from arena import calibration_set as cs
from arena import cli
from arena import eval as eval_mod
from arena.schema import MetricBundle, RunResult, ScenarioScore
from arena.scoring.calibration import calibrate
from arena.scoring.judge import JUDGE_PROMPT_VERSION, Judge
from arena.store import ArenaStore


def _result(number, passed, answer=None):
    return RunResult(
        run_id="r", scenario_id=f"s{number}", driver="live_agent",
        raw_output=f"answer {number} from me@example.com" if answer is None else answer,
        structured_output={"query": f"q{number}", "reference": "ref", "tool_trace": ["web_search"]},
        metrics=MetricBundle(), score=ScenarioScore(passed=passed),
    )


def _judge(prompts=None):
    def complete(prompt):
        if prompts is not None:
            prompts.append(prompt)
        return '{"score": 0.9}' if "GOODANS" in prompt else '{"score": 0.1}'
    return Judge(complete, model="test/judge")


def test_samples_mix_failed_and_passed_answers_without_private_data():
    run = [_result(n, passed=True) for n in range(6)] + [_result(7, passed=False), _result(8, False, answer="")]
    entries = cs.build_samples([run, run], limit=4)
    assert [e["scenario"] for e in entries] == ["s7", "s0", "s1", "s2"]  # no duplicates, no empty answer
    assert "me@example.com" not in json.dumps(entries)
    assert all(e["label"] == "" and e["reference"] == "ref" for e in entries)


def test_labels_are_saved_one_by_one(tmp_path):
    path = tmp_path / "samples.json"
    cs.write_entries(path, cs.build_samples([[_result(n, True) for n in range(4)]], 4))
    replies = iter(["x", "g", "s", "b", "q"])
    assert cs.label_entries(path, lambda _prompt: next(replies), lambda _text: None) == 2
    assert [e["label"] for e in cs.read_entries(path)] == ["good", "", "bad", ""]
    sample = cs.labelled(cs.read_entries(path))[0]
    assert (sample.reference, sample.tool_trace) == ("ref", ["web_search"])


@pytest.mark.parametrize("content", ["{}", "no json", '[{"question": "q"}]',
                                     '[{"question": "q", "answer": "a", "label": "ok"}]'])
def test_broken_sample_files_are_refused(tmp_path, content):
    path = tmp_path / "samples.json"
    path.write_text(content)
    with pytest.raises(ValueError):
        cs.read_entries(path)


def test_one_label_only_never_calibrates():
    samples = [(f"q{n}", "GOODANS", "good") for n in range(8)]
    result = calibrate(_judge(), samples, workers=3)
    assert result.agreement == 1.0
    assert not result.calibrated


def test_command_stores_the_result_and_silences_the_gate_warning(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("TOR_MODE", "false")
    store = ArenaStore(tmp_path)
    prompts = []
    monkeypatch.setattr(cli, "_store", lambda _args: store)
    monkeypatch.setattr(eval_mod, "build_judge", lambda *_args: (_judge(prompts), None))
    assert cli.main(["judge-calibrate"]) == 2  # no sample file yet

    entries = [{"question": "q", "answer": f"{'GOODANS' if n % 2 else 'weak'} {n}", "reference": "ref",
                "label": "good" if n % 2 else "bad"} for n in range(6)]
    cs.write_entries(cs.calibration_dir(store) / "samples.json", entries)
    assert "not calibrated" in cs.gate_warning(store, "test/judge", JUDGE_PROMPT_VERSION)
    assert cli.main(["judge-calibrate"]) == 0
    assert "agreement 100%" in capsys.readouterr().out
    assert all("ref" in prompt for prompt in prompts)
    assert cs.gate_warning(store, "test/judge", JUDGE_PROMPT_VERSION) is None
    assert cs.gate_warning(store, "test/judge", "v0") is not None  # other prompt version

    for entry in entries:
        entry["label"] = "bad" if entry["label"] == "good" else "good"
    cs.write_entries(cs.calibration_dir(store) / "samples.json", entries)
    assert cli.main(["judge-calibrate"]) == 1
    assert "failed its calibration" in cs.gate_warning(store, "test/judge", JUDGE_PROMPT_VERSION)


def test_existing_labels_are_never_overwritten(tmp_path, monkeypatch):
    store = ArenaStore(tmp_path)
    monkeypatch.setattr(cli, "_store", lambda _args: store)
    path = cs.calibration_dir(store) / "samples.json"
    path.write_text("[]")
    assert cli.main(["judge-calibrate", "--from-runs", "r1"]) == 2
    assert path.read_text() == "[]"
