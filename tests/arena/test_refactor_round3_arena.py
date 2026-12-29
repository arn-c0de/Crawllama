"""Helpers extracted in the third arena refactoring round."""

import argparse
import importlib.util
import json
import os
import stat
from pathlib import Path

import pytest

from arena import cli, store
from arena.collectors import llm_duration_ns
from arena.drivers._fakes import isolated_paths, offline_agent_config
from arena.eval import EvalOptions, volatile_scenarios
from arena.judging import redact_for_judge
from arena.loader import load_all_scenarios, scenario_index
from arena.redact import EMAIL_RE, KEY_PATTERNS, redact_keys, redact_text
from arena.schema import Event, Profile, RunManifest, code_label, dump_json, model_label
from arena.scoring.judge import MAX_ATTEMPTS, Judge
from arena.store import ArenaStore, write_secure

PROFILE = Profile(id="p", provider="ollama", model="qwen3:4b")


def _manifest(dirty: bool) -> RunManifest:
    return RunManifest(
        run_id="01RUN", created_at="2026-12-22T00:00:00+00:00", git_sha="0123456789abcdef",
        git_dirty=dirty, config_hash="sha256:a", profile=PROFILE, suite_id="smoke",
        scenario_set_hash="sha256:b", seed=0,
    )


# --------------------------------------------------------------------------- #
# store                                                                        #
# --------------------------------------------------------------------------- #
def test_write_secure_modes(tmp_path):
    path = tmp_path / "f.txt"
    write_secure(path, "a\n")
    write_secure(path, "b\n", flags=os.O_APPEND)
    assert path.read_text(encoding="utf-8") == "a\nb\n"
    assert stat.S_IMODE(path.stat().st_mode) == 0o600

    write_secure(path, "c")
    assert path.read_text(encoding="utf-8") == "c"

    with pytest.raises(FileExistsError):
        write_secure(path, "d", flags=os.O_EXCL)
    assert path.read_text(encoding="utf-8") == "c"


def test_underscore_names_stay_importable():
    assert store._write_secure is store.write_secure
    assert store._secure_mkdir is store.secure_mkdir
    assert store._jsonl is store.jsonl
    assert store._iter_jsonl is store.iter_jsonl
    assert store._rmtree is store.rmtree


def test_require_complete(tmp_path):
    arena_store = ArenaStore(tmp_path)
    with pytest.raises(ValueError, match="run 'missing' not found or incomplete"):
        arena_store.require_complete("missing")

    run_dir = arena_store.runs_dir / "r1"
    run_dir.mkdir(parents=True)
    (run_dir / store.COMPLETE_MARKER).write_text("")
    arena_store.require_complete("r1")


def test_read_run_returns_manifest_and_results(tmp_path):
    arena_store = ArenaStore(tmp_path)
    run_dir = arena_store.runs_dir / "01RUN"
    run_dir.mkdir(parents=True)
    (run_dir / "manifest.json").write_text(_manifest(False).model_dump_json(), encoding="utf-8")
    (run_dir / "results.jsonl").write_text("", encoding="utf-8")
    (run_dir / store.COMPLETE_MARKER).touch()

    manifest, results = arena_store.read_run("01RUN")

    assert manifest.run_id == "01RUN"
    assert results == []


# --------------------------------------------------------------------------- #
# loader / eval                                                                #
# --------------------------------------------------------------------------- #
def test_scenario_index_matches_the_cases():
    scenarios = load_all_scenarios()
    categories, volatile = scenario_index()

    assert categories == {sid: sc.category for sid, sc in scenarios.items()}
    assert volatile == {sid for sid, sc in scenarios.items() if "volatile" in sc.tags}
    assert volatile_scenarios() == volatile


def test_redact_answers_only_for_cloud_judges():
    assert EvalOptions(judge="claude-cli").redact_answers is True
    assert EvalOptions(judge="anthropic").redact_answers is True
    assert EvalOptions(judge="openai-compat").redact_answers is False


# --------------------------------------------------------------------------- #
# redaction                                                                    #
# --------------------------------------------------------------------------- #
def test_redact_keys_masks_tokens_only():
    text = "key sk-abcdefghijklmnop1234 mail bob@example.com ip 10.0.0.1"
    assert redact_keys(text) == "key [REDACTED_KEY] mail bob@example.com ip 10.0.0.1"


def test_redact_text_still_covers_all_categories():
    out = redact_text("sk-abcdefghijklmnop1234 bob@example.com 10.0.0.1 +49 170 1234567")
    assert out == "[REDACTED_KEY] [REDACTED_EMAIL] [REDACTED_IP] [REDACTED_PHONE]"
    assert EMAIL_RE.fullmatch("bob@example.com")
    assert len(KEY_PATTERNS) == 8


def test_redact_for_judge_keeps_ips_and_numbers():
    out = redact_for_judge("bob@example.com +49 170 1234567 ghp_abcdefghijklmnopqrstuv 10.0.0.1 42")
    assert out == "[REDACTED_EMAIL] [REDACTED_PHONE] [REDACTED_KEY] 10.0.0.1 42"
    assert redact_for_judge(None) is None


# --------------------------------------------------------------------------- #
# collectors / schema                                                          #
# --------------------------------------------------------------------------- #
def test_llm_duration_counts_llm_events_only():
    events = [
        Event(event_id="1", seq=1, name="llm.completed", started_ns=0, duration_ns=1_500),
        Event(event_id="2", seq=2, name="tool.completed", started_ns=0, duration_ns=9_000),
        Event(event_id="3", seq=3, name="llm.completed", started_ns=0, duration_ns=500),
    ]
    assert llm_duration_ns(events) == 2_000
    assert llm_duration_ns([]) == 0


def test_labels():
    assert model_label(PROFILE) == "ollama:qwen3:4b"
    assert code_label(_manifest(False)) == "0123456789abcdef"
    assert code_label(_manifest(True)) == "0123456789abcdef+dirty"
    assert code_label(_manifest(True), 12) == "0123456789ab+dirty"
    assert code_label(_manifest(True), 10, dirty="+") == "0123456789+"


def test_dump_json_matches_json_dumps():
    profile = Profile(id="ü", provider="mock", model="mock")
    assert dump_json(profile) == json.dumps(profile.model_dump(), indent=2)
    assert "\\u00fc" in dump_json(profile)
    assert dump_json(profile, indent=0) == json.dumps(profile.model_dump(), indent=0)


# --------------------------------------------------------------------------- #
# judge                                                                        #
# --------------------------------------------------------------------------- #
def _judge(replies: list[str]) -> tuple[Judge, list[int]]:
    calls: list[int] = []
    queue = list(replies)
    return Judge(lambda _prompt: queue.pop(0), on_call=lambda: calls.append(1)), calls


def test_ask_returns_first_accepted_reply():
    judge, calls = _judge(["not json", '{"winner": "tie", "rationale": "same"}'])
    result = judge.pairwise("q", "a", "b")

    assert (result.failed, result.winner, result.attempts) == (False, "tie", 2)
    assert result.raw == ["not json", '{"winner": "tie", "rationale": "same"}']
    assert len(calls) == 2


def test_ask_gives_up_after_max_attempts():
    judge, calls = _judge(['{"winner": "nobody"}'] * MAX_ATTEMPTS)
    result = judge.pairwise("q", "a", "b")

    assert (result.failed, result.winner, result.attempts) == (True, None, MAX_ATTEMPTS)
    assert len(result.raw) == MAX_ATTEMPTS == len(calls)


def test_pointwise_retries_on_out_of_range_score():
    judge, _calls = _judge(['{"score": 7}', '{"score": 0.5, "rationale": "ok", "hallucination": "false"}'])
    result = judge.pointwise("q", "a")

    assert (result.failed, result.score, result.attempts) == (False, 0.5, 2)
    assert (result.rationale, result.hallucination, result.criteria) == ("ok", False, {})


def test_pointwise_failure_keeps_raw_replies():
    judge, _calls = _judge(["x"] * MAX_ATTEMPTS)
    result = judge.pointwise("q", "a")

    assert (result.failed, result.score, result.attempts) == (True, None, MAX_ATTEMPTS)
    assert result.raw == ["x"] * MAX_ATTEMPTS


# --------------------------------------------------------------------------- #
# drivers                                                                      #
# --------------------------------------------------------------------------- #
def test_offline_agent_config(tmp_path):
    config = offline_agent_config(tmp_path)
    assert config == {
        "llm": {"provider": "ollama", "model": "fake"},
        "rag": {"enabled": False},
        "cache": {"enabled": False},
        "paths": {
            "session_file": str(tmp_path / "session.json"),
            "embeddings_dir": str(tmp_path / "embeddings"),
        },
    }
    assert offline_agent_config(tmp_path, session_file=False)["paths"] == {
        "embeddings_dir": str(tmp_path / "embeddings")
    }
    assert list(isolated_paths(tmp_path)) == ["session_file", "embeddings_dir"]


# --------------------------------------------------------------------------- #
# cli                                                                          #
# --------------------------------------------------------------------------- #
def test_fail_prints_label_and_returns_2(capsys):
    assert cli._fail(ValueError("boom")) == 2
    assert cli._fail(ValueError("nope"), "REFUSED") == 2
    assert capsys.readouterr().err == "ERROR: boom\nREFUSED: nope\n"


def test_gate_exit():
    gated, plain = argparse.Namespace(gate=True), argparse.Namespace(gate=False)
    assert cli._gate_exit(gated, True) == 1
    assert cli._gate_exit(gated, False) == 0
    assert cli._gate_exit(plain, True) == 0


def test_runs_complete_reports_the_first_gap(tmp_path, capsys):
    assert cli._runs_complete(ArenaStore(tmp_path), "a", "b") is False
    assert capsys.readouterr().err == "run 'a' not found or incomplete\n"


# --------------------------------------------------------------------------- #
# scripts/secret_scanner.py                                                    #
# --------------------------------------------------------------------------- #
def _secret_scanner():
    path = Path(__file__).resolve().parents[2] / "scripts" / "secret_scanner.py"
    spec = importlib.util.spec_from_file_location("secret_scanner_under_test", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_secret_scanner_console_and_report_share_the_fields(tmp_path, capsys):
    module = _secret_scanner()
    scanner = module.SecretScanner.__new__(module.SecretScanner)
    finding = {"file": "a.py", "line": 3, "pattern": "API key", "redacted": "<redacted>", "context": "x = ..."}

    scanner.print_results([finding])
    console = capsys.readouterr().out
    assert (
        "📁 File: a.py\n📍 Line: 3\n🔍 Pattern: API key\n⚠️  Match: <redacted>\n📝 Context: x = ...\n"
        + "-" * 40 + "\n"
    ) in console

    report = tmp_path / "report.txt"
    scanner.generate_report([finding], str(report))
    assert report.read_text(encoding="utf-8") == (
        "Secret Scanner Report - 1 Findings\n" + "=" * 60 + "\n\n"
        "File: a.py\nLine: 3\nPattern: API key\nMatch: <redacted>\nContext: x = ...\n" + "-" * 40 + "\n"
    )
