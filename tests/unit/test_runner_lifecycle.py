"""Test dashboard process bookkeeping and result delivery without spawning pytest."""
import subprocess
from unittest.mock import Mock

import pytest

from core.health.test_runner import TestRunner


@pytest.fixture
def runner():
    return TestRunner(max_workers=1, use_json_report=False)


FILES = [{"file": f"test_{number}.py", "function_count": 1} for number in range(5)]


@pytest.mark.parametrize("parallel", [False, True])
def test_stop_from_progress_does_not_dispatch_more_files(runner, monkeypatch, parallel):
    run = Mock(side_effect=lambda test: {"test_file": test, "status": "passed"})
    monkeypatch.setattr(runner, "_run_test_file", run)
    results = runner.run_all_tests(FILES, lambda _: runner.stop(), parallel)
    assert len(results) == 1
    run.assert_called_once_with(FILES[0])


@pytest.mark.parametrize("parallel", [False, True])
def test_callback_failure_is_not_replayed_as_test_failure(runner, monkeypatch, parallel):
    monkeypatch.setattr(runner, "_run_test_file", lambda test: {"test_file": test, "status": "passed"})
    callback = Mock(side_effect=RuntimeError("progress unavailable"))
    with pytest.raises(RuntimeError, match="progress unavailable"):
        runner.run_all_tests(FILES, callback, parallel)
    assert callback.call_count == 1


def test_single_run_resets_stop_and_text_mode_needs_no_report(runner, monkeypatch):
    runner.stop()
    monkeypatch.setattr("tempfile.NamedTemporaryFile", Mock(side_effect=AssertionError("unnecessary report")))
    monkeypatch.setattr(runner, "_execute_pytest", lambda *_: subprocess.CompletedProcess([], 0, "1 passed in 0.1s", ""))
    assert runner.run_single_test(FILES[0])["status"] == "passed"
    assert not runner.stop_requested
    assert not runner.running_tests


def test_report_setup_failure_unregisters_test(runner, monkeypatch):
    runner.use_json_report = True
    monkeypatch.setattr("tempfile.NamedTemporaryFile", Mock(side_effect=OSError("disk full")))
    assert runner.run_single_test(FILES[0])["status"] == "error"
    assert not runner.running_tests


def test_command_failure_removes_temp_report(runner, monkeypatch, tmp_path):
    runner.use_json_report = True
    monkeypatch.setattr("tempfile.tempdir", str(tmp_path))
    monkeypatch.setattr(runner, "_build_pytest_command", Mock(side_effect=ValueError("bad command")))
    assert runner.run_single_test(FILES[0])["status"] == "error"
    assert not runner.running_tests
    assert not list(tmp_path.iterdir())


@pytest.mark.parametrize("payload", ["[]", '{"summary": null}', '{"summary": {"passed": "invalid"}}'])
def test_unusable_report_recovers_text_results(runner, tmp_path, payload):
    runner.use_json_report = True
    report = tmp_path / "report.json"
    report.write_text(payload)
    run = subprocess.CompletedProcess([], 0, "3 passed in 0.1s", "")
    result = runner._parse_run_result(FILES[0], run, 0.1, str(report), [])
    assert result["status"] == "passed"
    assert result["passed"] == 3
    assert "JSON" in result["error"]


def test_nonzero_process_exit_overrides_partial_success(runner):
    report = {"summary": {"passed": 1, "total": 1}, "tests": []}
    assert runner._parse_json_report(FILES[0], report, 0.1, 3)["status"] == "error"


def test_text_and_json_agree_on_setup_errors(runner):
    report = {"summary": {"error": 2, "passed": 3, "total": 5}}
    text = runner._parse_text_output(FILES[0], "3 passed, 2 errors in 0.1s", "", 0.1, 1)
    parsed = runner._parse_json_report(FILES[0], report, 0.1, 1)
    for field in ("passed", "failed", "total", "status"):
        assert text[field] == parsed[field]


def test_expected_failures_are_distinct_from_broken_runs(runner):
    text = runner._parse_text_output(FILES[0], "1 xfailed in 0.1s", "", 0.1, 0)
    report = {"summary": {"xfailed": 1, "total": 1}}
    parsed = runner._parse_json_report(FILES[0], report, 0.1, 0)
    for result in (text, parsed):
        assert result["status"] == "skipped"
        assert result["skipped"] == result["total"] == 1


def test_mixed_setup_and_assertion_failures_are_counted(runner):
    from core.health.result_parser import ResultParser

    report = {"summary": {"passed": 1, "failed": 1, "error": 1, "total": 3}}
    text = runner._parse_text_output(FILES[0], "1 failed, 1 passed, 1 error in 0.1s", "", 0.1, 1)
    parsed = runner._parse_json_report(FILES[0], report, 0.1, 1)
    for result in (text, parsed):
        parser = ResultParser()
        parser.add_result(result)
        assert parser.get_summary()["failed"] == 2
        assert parser.get_summary()["total_tests"] == 3


def test_timeout_of_single_method_only_counts_selected_test(runner, monkeypatch):
    monkeypatch.setattr(runner, "_execute_pytest", Mock(side_effect=subprocess.TimeoutExpired("pytest", 1)))
    file = {"file": "tests.py", "function_count": 40}
    result = runner.run_single_test(file, "Example::test_method")
    assert result["status"] == "timeout"
    assert result["total"] == 1
    assert file["function_count"] == 40


def test_output_without_summary_line_counts_verdicts(runner):
    stdout = (
        "tests\\unit\\test_a.py::TestThing::test_one[x-1] PASSED [ 33%]\n"
        "tests/unit/test_a.py::test_two FAILED [ 66%]\n"
        "tests/unit/test_a.py::test_three SKIPPED [100%]\n"
    )
    result = runner._parse_text_output(FILES[0], stdout, "", 0.1, 1)
    assert (result["passed"], result["failed"], result["skipped"], result["test_errors"]) == (1, 1, 1, 0)
    assert result["status"] == "failed"
    assert [(d["name"], d["outcome"]) for d in result["details"]] == [
        ("test_one[x-1]", "passed"), ("test_two", "failed"), ("test_three", "skipped"),
    ]
