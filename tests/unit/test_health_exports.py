"""Private, consistent exports from the dashboard's pytest results."""
import json
import os
from unittest.mock import Mock

import pytest

from core.health.result_parser import ResultParser
from core.health.test_runner import TestRunner


@pytest.fixture
def parser():
    parser = ResultParser()
    parser.add_result({
        "test_file": {"filename": "<test>.py", "category": "unit"},
        "status": "timeout", "total": 3, "passed": 1, "failed": 0,
        "error": "Test execution timeout", "duration": 30,
        "details": [{"name": "example", "outcome": "passed", "duration": 1}],
    })
    return parser


def test_json_summary_and_html_agree_on_timeouts(parser):
    exported = parser.export_json()
    assert exported["summary"]["failed"] == 2
    assert exported["failed_tests"][0]["error"] == "Test execution timeout"
    assert exported["category_summary"]["unit"]["failed"] == 2
    html = parser.export_html()
    assert "Failed: 2" in html
    assert "TIMEOUT" in html
    assert "<test>" not in html
    assert '<meta charset="utf-8">' in html


def test_json_snapshot_does_not_alias_parser(parser):
    snapshot = parser.export_json()
    snapshot["results"][0]["test_file"]["category"] = "changed"
    assert parser.results[0]["test_file"]["category"] == "unit"
    parser.add_result({"test_file": {"filename": "other.py"}})
    assert len(snapshot["results"]) == 1


@pytest.mark.parametrize("phase", ["setup", "call", "teardown"])
def test_failed_phase_and_duration_reach_report(phase):
    test = {"nodeid": "test_x.py::Feature::test_sample", "outcome": "failed" if phase == "call" else "error"}
    for index, name in enumerate(("setup", "call", "teardown"), start=1):
        test[name] = {"duration": index, "outcome": "passed"}
    test[phase].update(outcome="failed", longrepr="test issue", crash={"message": "trace"})
    runner = TestRunner(use_json_report=False)
    report = {"summary": {test["outcome"]: 1, "total": 1}, "tests": [test]}
    result = runner._parse_json_report({"filename": "test_x.py"}, report, 7, 1)
    parser = ResultParser()
    parser.add_result(result)
    detail = result["details"][0]
    assert detail["duration"] == 6
    assert detail["traceback"] == "trace"
    assert parser.get_failed_tests()[0]["error"] == "test issue"
    assert parser.get_slowest_tests()[0]["duration"] == 6
    assert parser.get_slowest_tests(-1) == []


@pytest.mark.parametrize("kind", ["json", "html", "log"])
@pytest.mark.parametrize("failure", [False, True])
def test_dashboard_writes_private_files_and_keeps_previous_on_error(parser, kind, failure, tmp_path, monkeypatch):
    pytest.importorskip("tkinter")
    from core.health import dashboard
    from core.health.widgets.log_viewer import LogViewer

    path = tmp_path / "report"
    path.write_text("previous")
    path.chmod(0o644)
    monkeypatch.setattr(dashboard.filedialog, "asksaveasfilename", lambda **kwargs: str(path))
    monkeypatch.setattr(dashboard, "messagebox", Mock())
    if failure:
        monkeypatch.setattr(os, "replace", Mock(side_effect=OSError("disk full")))
    if kind == "log":
        viewer = LogViewer.__new__(LogViewer)
        viewer.text = Mock()
        viewer.text.get.return_value = "log"
        viewer._show_status = Mock()
        viewer.export_to_file()
    else:
        ui = dashboard.HealthDashboard.__new__(dashboard.HealthDashboard)
        ui.parser = parser
        (ui._export_json if kind == "json" else ui._export_html)()
    assert list(tmp_path.iterdir()) == [path]
    if failure:
        assert path.read_text() == "previous"
    else:
        assert path.read_text() != "previous"
        if os.name == "posix":
            assert path.stat().st_mode & 0o777 == 0o600
        if kind == "json":
            assert json.loads(path.read_text())["summary"]["failed"] == 2
