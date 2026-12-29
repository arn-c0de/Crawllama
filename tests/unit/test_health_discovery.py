"""Regression coverage for the health dashboard's pytest integration."""

import pytest

from core.health.test_collector import TestCollector
from core.health.test_runner import TestRunner


def test_dashboard_helpers_are_not_pytest_suites():
    assert TestCollector.__test__ is False
    assert TestRunner.__test__ is False


def test_arena_discovery_ignores_checkout_parent_and_filename(tmp_path):
    root = tmp_path / "unit" / "tests"
    arena = root / "arena"
    arena.mkdir(parents=True)
    (arena / "test_scoring.py").write_text("def test_score(): pass\n")
    (root / "test_scoring.py").write_text("def test_other(): pass\n")
    collector = TestCollector(str(root))
    discovered = collector.discover_tests()
    assert collector.get_category_summary(discovered) == {"arena": 1, "quality": 1}
    assert collector.get_total_test_count(discovered) == 2


@pytest.mark.parametrize(("summary", "expected"), [
    ("2 failed, 12 passed, 1 skipped, 3 errors in 0.32s", (12, 2, 1, 3)),
    ("1 passed, 55 deselected, 1 warning in 0.12s", (1, 0, 0, 0)),
    ("1 skipped, 1 xfailed, 2 xpassed in 0.05s", (0, 0, 1, 0)),
    ("\x1b[32m7 passed\x1b[0m in 0.01s", (7, 0, 0, 0)),
    ("=== 9 passed, 1 error in 90.20s (0:01:30) ===", (9, 0, 0, 1)),
])
def test_final_pytest_summary_overrides_captured_text(summary, expected):
    stdout = "=== 100 passed in 1.0s ===\nE   assert ' FAILED' == ' PASSED'\n"
    assert TestRunner._count_text_outcomes(stdout + summary + "\n") == expected


def test_incomplete_output_ignores_embedded_summary():
    stdout = "f.py::test_a PASSED [100%]\nlog says 8 failed in 0.30s\n"
    assert TestRunner._count_text_outcomes(stdout) == (1, 0, 0, 0)
