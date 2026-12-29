"""Tests for the helpers introduced in the third core-services refactoring round."""
import importlib.util
import json
import warnings
from pathlib import Path

import pytest

from core.health import palette
from core.health.result_parser import REPORT_CSS_TEMPLATE, STATUS_COLORS
from core.health.test_runner import TestRunner
from core.memory.constants import now_iso
from utils.redis_utils import SecurityStoreUnavailable, security_store_errors
from utils.units import BYTES_PER_GB, BYTES_PER_MB, bytes_to_gb

PROJECT_ROOT = Path(__file__).resolve().parents[2]


def test_gigabyte_helpers():
    assert BYTES_PER_GB == 1024 * BYTES_PER_MB
    assert bytes_to_gb(3 * BYTES_PER_GB) == 3


def test_security_store_errors_wraps_any_failure():
    with pytest.raises(SecurityStoreUnavailable, match="store down") as caught:
        with security_store_errors("store down"):
            raise ConnectionError("boom")
    assert isinstance(caught.value.__cause__, ConnectionError)


def test_security_store_errors_passes_through_success():
    with security_store_errors("unused"):
        value = 1
    assert value == 1


def test_manager_store_messages_unchanged():
    from core import csrf_manager, rbac_manager

    assert rbac_manager._ROLE_STORE_DOWN == "Role storage temporarily unavailable"
    assert csrf_manager._TOKEN_STORE_DOWN == "CSRF token storage temporarily unavailable"


def test_health_singletons_are_lazy_singletons():
    from core.health import integration

    tracker = integration.get_performance_tracker()
    assert integration.get_performance_tracker() is tracker
    assert integration.get_alert_system() is integration.get_alert_system()


def test_shutdown_monitoring_stops_and_forgets_the_monitor(monkeypatch):
    from core.health import integration

    stopped = []

    class FakeMonitor:
        def stop(self):
            stopped.append(True)

    accessor = integration.get_system_monitor
    accessor.cache_clear()
    monkeypatch.setattr(accessor, "_factory", FakeMonitor)
    try:
        integration.shutdown_monitoring()  # nothing created yet: no-op
        assert stopped == []
        assert isinstance(accessor(), FakeMonitor)
        integration.shutdown_monitoring()
        assert stopped == [True]
        assert accessor.peek() is None
    finally:
        accessor.cache_clear()


def test_report_css_uses_palette_colors():
    css = REPORT_CSS_TEMPLATE.format(
        status_color="#000",
        passed=palette.INDICATOR_PASSED,
        failed=palette.INDICATOR_FAILED,
        skipped=palette.INDICATOR_SKIPPED,
    )
    assert ".passed { color: #10b981; }" in css
    assert ".failed { color: #ef4444; }" in css
    assert css.endswith(".skipped { color: #6b7280; }")
    assert STATUS_COLORS["passed"] == "#10b981"
    assert STATUS_COLORS["skipped"] == "#6b7280"


def test_crash_results_keep_key_order_and_counts():
    test_file = {"function_count": 4}
    keys = ["test_file", "status", "duration", "passed", "failed", "skipped", "total", "error", "details"]

    timeout = TestRunner._create_timeout_result(test_file, 2.5)
    assert list(timeout) == keys
    assert (timeout["status"], timeout["failed"], timeout["total"]) == ("timeout", 0, 4)
    assert timeout["error"] == "Test execution timeout (>2.5s)"

    error = TestRunner._crash_result(test_file, "error", 0, 4, "boom")
    assert list(error) == keys
    assert (error["status"], error["failed"], error["error"]) == ("error", 4, "boom")


def test_now_iso_is_naive_local_iso():
    from datetime import datetime

    parsed = datetime.fromisoformat(now_iso())
    assert parsed.tzinfo is None


def test_memory_write_data_and_email_lookup(tmp_path):
    from core.memory.store import MemoryStore

    store = MemoryStore(memory_file=str(tmp_path / "memory.json"))
    store.remember_email("Person@Example.com")
    assert store._find_email_entry("person@example.com")["value"] == "person@example.com"
    assert store._find_email_entry("other@example.com") is None

    target = tmp_path / "copy.json"
    store._write_data(target)
    assert json.loads(target.read_text(encoding="utf-8"))["emails"][0]["value"] == "person@example.com"


def test_cache_locate_reports_memory_hit_and_missing_file(tmp_path):
    from core.cache import CacheManager

    cache = CacheManager(cache_dir=str(tmp_path))
    resolved, content, key_hash, cache_file = cache._locate("absent", emit_miss=False)
    assert (resolved, content) == (True, None)
    assert cache_file == cache._entry_path(key_hash)

    cache.set("present", {"a": 1})
    assert cache._locate("present", emit_miss=False)[:2] == (True, {"a": 1})
    assert [path.suffix for path in cache._entry_files()] == [".json"]

    cache._mem_cache.clear()
    assert cache._locate("present", emit_miss=False)[0] is False
    assert cache.get("present") == {"a": 1}


def test_lazy_loader_wrappers_keep_warning_texts():
    from core import lazy_loader

    expected = {
        lazy_loader.LazyLoader: "LazyLoader is deprecated. Use UnifiedLoader from core.unified_loader instead.",
        lazy_loader.ToolLoader: "ToolLoader is deprecated. Use UnifiedLoader from core.unified_loader instead.",
        lazy_loader.PluginLoader: "PluginLoader is deprecated. Use UnifiedLoader from core.unified_loader instead.",
    }
    for factory, message in expected.items():
        with warnings.catch_warnings(record=True) as caught:
            warnings.simplefilter("always")
            factory()
        assert [str(w.message) for w in caught] == [message]
        assert caught[0].filename == __file__

    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter("always")
        lazy_loader.get_tool_loader()
    assert str(caught[0].message) == (
        "get_tool_loader() is deprecated. Use get_unified_loader() from core.unified_loader instead."
    )
    assert caught[0].filename == __file__


def test_health_dashboard_script_dashboard_table():
    spec = importlib.util.spec_from_file_location("health_dashboard_script", PROJECT_ROOT / "health-dashboard.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)

    assert set(module._DASHBOARDS) == {"1", "2"}
    calls = []
    module._DASHBOARDS["9"] = ("Fake", lambda: False, lambda: calls.append("launch") or 0)
    assert module._check_and_launch("9") == 1
    assert calls == []
    module._DASHBOARDS["9"] = ("Fake", lambda: True, lambda: calls.append("launch") or 0)
    assert module._check_and_launch("9") == 0
    assert calls == ["launch"]

    def boom():
        raise RuntimeError("x")

    def interrupted():
        raise KeyboardInterrupt

    assert module._run_dashboard(boom, lambda: None) == 1
    assert module._run_dashboard(interrupted, lambda: calls.append("interrupt")) == 0
    assert calls[-1] == "interrupt"
