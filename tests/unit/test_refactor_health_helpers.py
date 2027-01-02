"""Tests for the helpers extracted in core/health."""
import importlib.util
import time
from datetime import datetime
from pathlib import Path

import pytest

from core.health.alert_system import (
    MAX_ALERT_HISTORY,
    AlertLevel,
    AlertRule,
    AlertSystem,
    ComponentHealthAlertRule,
    PerformanceAlertRule,
)
from core.health.component_checker import ComponentHealth, HealthStatus, _result
from core.health.performance_tracker import PerformanceTracker, _nearest_rank
from core.health.result_parser import CRASHED_STATUSES, FAILED_STATUSES, ResultParser
from core.health.rich_dashboard import RichHealthDashboard
from core.health.test_collector import CATEGORY_DIRS, TestCollector
from core.health.test_runner import TestRunner

REPO_ROOT = Path(__file__).resolve().parents[2]


@pytest.mark.parametrize(
    ("values", "fraction", "expected"),
    [
        ([100.0, 900.0], 0.50, 100.0),
        ([float(n) for n in range(1, 21)], 0.95, 19.0),
        ([float(n) for n in range(1, 21)], 0.99, 20.0),
        ([7.0], 0.50, 7.0),
    ],
)
def test_nearest_rank(values, fraction, expected):
    assert _nearest_rank(values, fraction) == expected


def test_performance_stats_use_nearest_rank_and_success_count():
    tracker = PerformanceTracker()
    for duration, success in ((100, True), (900, False), (300, True), (500, True)):
        tracker.record("op", duration, success=success)
    stats = tracker.get_stats("op")
    assert (stats.count, stats.p50_duration_ms, stats.p95_duration_ms) == (4, 300, 900)
    assert stats.success_rate == 75.0
    tracker.clear("op")
    tracker.clear("never-recorded")
    assert tracker.get_stats("op") is None


def test_alert_rule_fire_respects_condition_and_cooldown():
    rule = AlertRule("demo", AlertLevel.INFO)
    assert rule._fire([], lambda: "unused") is None
    assert rule.last_alert_time is None
    assert rule._fire(["x"], lambda: "fired") == "fired"
    assert rule.last_alert_time is not None
    assert rule._fire(["x"], lambda: "again") is None


def test_component_and_performance_rules_messages():
    health = {
        "A": ComponentHealth("A", HealthStatus.UNHEALTHY, "", 0.0, datetime.now()),
        "B": ComponentHealth("B", HealthStatus.HEALTHY, "", 0.0, datetime.now()),
    }
    assert ComponentHealthAlertRule().check({"component_health": health}) == "Unhealthy components: A"
    assert ComponentHealthAlertRule().check({}) is None
    assert ComponentHealthAlertRule().check({"component_health": {"B": health["B"]}}) is None

    tracker = PerformanceTracker()
    tracker.record("slow", 6000)
    tracker.record("fast", 10)
    message = PerformanceAlertRule().check({"performance_stats": tracker.get_all_stats()})
    assert message == "Slow operations detected: slow (P95: 6000ms)"
    assert PerformanceAlertRule().check({"performance_stats": {}}) is None


def test_alert_lookup_and_history_cap():
    system = AlertSystem()
    for index in range(MAX_ALERT_HISTORY + 5):
        system._create_alert(AlertLevel.INFO, "c", f"m{index}")
    assert len(system.alerts) == MAX_ALERT_HISTORY
    first, second = system.alerts[0], system.alerts[1]
    system.acknowledge_alert(first.id)
    system.resolve_alert(second.id)
    system.acknowledge_alert("missing")
    system.resolve_alert("missing")
    assert (first.acknowledged, first.resolved) == (True, False)
    assert (second.acknowledged, second.resolved) == (True, True)
    assert system.get_alert_summary()["info"] == MAX_ALERT_HISTORY - 2


def test_result_builder_times_from_start():
    result = _result("X", HealthStatus.DEGRADED, "msg", time.perf_counter() - 0.5, details={"k": 1})
    assert (result.name, result.status, result.message, result.details) == (
        "X", HealthStatus.DEGRADED, "msg", {"k": 1})
    assert 400 <= result.response_time_ms < 5000
    assert _result("X", HealthStatus.HEALTHY, "m", time.perf_counter()).details is None


@pytest.mark.parametrize("nested", [True, False])
async def test_config_check_reports_missing_keys(tmp_path, nested):
    import json

    from core.health.component_checker import ComponentHealthChecker

    settings = {"model": "m"}
    (tmp_path / "config.json").write_text(json.dumps({"llm": settings} if nested else settings))
    result = await ComponentHealthChecker(tmp_path)._check_config()
    assert result.status == HealthStatus.DEGRADED
    assert result.message == "Missing config keys: base_url"
    assert result.details == {"config_keys": 1}


def test_failed_statuses_and_summary():
    assert CRASHED_STATUSES == ("error", "timeout")
    assert FAILED_STATUSES == ("failed", "error", "timeout")
    parser = ResultParser()
    file_info = {"filename": "test_x.py", "category": "unit"}
    parser.add_result({"test_file": file_info, "status": "failed", "passed": 1, "failed": 2, "total": 3})
    parser.add_result({"test_file": file_info, "status": "timeout", "total": 4})
    parser.add_result({"test_file": {"filename": "test_y.py"}, "status": "error", "total": 0})
    summary = parser.get_summary()
    assert (summary["failed"], summary["errors"], summary["timeout"], summary["status"]) == (7, 1, 1, "failed")
    assert parser.get_category_summary() == {
        "unit": {"files": 2, "tests": 7, "passed": 1, "failed": 6, "skipped": 0},
        "other": {"files": 1, "tests": 0, "passed": 0, "failed": 1, "skipped": 0},
    }


def test_text_outcome_fallback_counts():
    plain = "a.py::test_a PASSED\na.py::test_b FAILED\na.py::test_c SKIPPED\nx ERROR\n"
    assert TestRunner._count_text_outcomes(plain) == (1, 1, 1, 1)
    glued = "test_aPASSED [ 50%]\ntest_bFAILED [100%]\n"
    assert TestRunner._count_text_outcomes(glued) == (1, 1, 0, 0)


def test_text_outcome_fallback_counts_coloured_verdicts():
    # "--color=yes" without a summary line (truncated run).
    coloured = (
        "a.py::test_a \x1b[32mPASSED\x1b[0m\x1b[32m [ 25%]\x1b[0m\n"
        "a.py::test_b \x1b[31mFAILED\x1b[0m\x1b[31m [ 50%]\x1b[0m\n"
        "a.py::test_c \x1b[33mSKIPPED\x1b[0m (why)\x1b[31m [ 75%]\x1b[0m\n"
        "a.py::test_d \x1b[31mERROR\x1b[0m\x1b[31m [100%]\x1b[0m\n"
    )
    assert TestRunner._count_text_outcomes(coloured) == (1, 1, 1, 1)
    assert TestRunner._count_verdict_words(coloured) == (1, 1, 1, 1)


def test_collector_category_dirs(tmp_path):
    for category in CATEGORY_DIRS:
        (tmp_path / category).mkdir()
        (tmp_path / category / f"test_{category}_thing.py").write_text("def test_it():\n    pass\n")
    found = TestCollector(str(tmp_path)).discover_tests()
    assert sorted(test["category"] for test in found) == sorted(CATEGORY_DIRS)


def test_rich_dashboard_icon_tables(tmp_path):
    dashboard = RichHealthDashboard.__new__(RichHealthDashboard)
    assert dashboard._get_health_icon(HealthStatus.HEALTHY) == ("✓", "green")
    assert dashboard._get_health_icon(HealthStatus.DEGRADED) == ("⚠", "yellow")
    assert dashboard._get_health_icon(HealthStatus.UNHEALTHY) == ("✗", "red")
    assert dashboard._get_health_icon(HealthStatus.UNKNOWN) == ("?", "dim")
    assert dashboard._get_alert_icon(AlertLevel.CRITICAL) == ("🔴", "red bold")
    assert dashboard._get_alert_icon(AlertLevel.ERROR) == ("🟠", "red")
    assert dashboard._get_alert_icon(AlertLevel.WARNING) == ("🟡", "yellow")
    assert dashboard._get_alert_icon(AlertLevel.INFO) == ("🔵", "blue")
    assert dashboard._create_bar(50, 100, "green") == "[green]" + "█" * 10 + "░" * 10 + "[/green]"


def test_entry_point_missing_modules():
    spec = importlib.util.spec_from_file_location("health_dashboard_entry", REPO_ROOT / "scripts" / "health-dashboard.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    assert module._missing_modules("json", "definitely_not_a_module_xyz") == ["definitely_not_a_module_xyz"]
    assert module._missing_modules() == []


def test_widget_text_helpers():
    pytest.importorskip("tkinter")
    from core.health.widgets.progress_panel import progress_text
    from core.health.widgets.status_card import format_duration

    assert progress_text(0, 0) == "0/0 tests (0%)"
    assert progress_text(1, 3) == "1/3 tests (33%)"
    assert [format_duration(s) for s in (0, 59.94, 60, 3599, 3600)] == ["0.0s", "59.9s", "1.0m", "60.0m", "1.0h"]
