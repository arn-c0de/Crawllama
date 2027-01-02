"""Monitoring must observe the application without changing its state."""
import asyncio
import json
import os
from concurrent.futures import ThreadPoolExecutor
from threading import Event
from unittest.mock import Mock

import pytest

from core.health import integration
from core.health.performance_tracker import PerformanceTimer, PerformanceTracker
from core.health.system_monitor import SystemMonitor
from core.memory import store as memory_store


@pytest.mark.parametrize("change", ["record", "clear", "reset"])
def test_stale_calculation_cannot_repopulate_stats_cache(change, monkeypatch):
    tracker = PerformanceTracker(max_history=1)
    tracker.record("op", 10)
    calculate = tracker._calculate_stats
    started, release = Event(), Event()

    def delayed(*args):
        started.set()
        assert release.wait(3)
        return calculate(*args)

    monkeypatch.setattr(tracker, "_calculate_stats", delayed)
    with ThreadPoolExecutor(max_workers=1) as pool:
        first = pool.submit(tracker.get_stats, "op")
        try:
            assert started.wait(2)
            if change == "record":
                tracker.record("op", 90)
            else:
                tracker.clear("op" if change == "clear" else None)
        finally:
            release.set()
        assert first.result().avg_duration_ms == 10

    current = tracker.get_stats("op")
    if change == "record":
        assert current.avg_duration_ms == 90
    else:
        assert current is None


def test_recent_metrics_respect_nonpositive_limits_and_order():
    tracker = PerformanceTracker()
    for value in (1, 2, 3):
        tracker.record("op", value)
    assert tracker.get_recent_metrics("op", 0) == []
    assert tracker.get_recent_metrics("op", -1) == []
    assert [m.duration_ms for m in tracker.get_recent_metrics("op", 2)] == [3, 2]


def test_reused_timer_does_not_inherit_failure():
    tracker = PerformanceTracker()
    timer = PerformanceTimer(tracker, "op")
    with timer:
        timer.mark_failure()
    with timer:
        pass
    assert tracker.get_stats("op").success_rate == 50


@pytest.mark.asyncio
async def test_cancelled_async_calls_are_not_counted_as_success(monkeypatch):
    tracker = PerformanceTracker()
    monkeypatch.setattr(integration, "get_performance_tracker", lambda: tracker)

    @integration.monitored_async("op")
    async def work():
        raise asyncio.CancelledError

    with pytest.raises(asyncio.CancelledError):
        await work()
    assert tracker.get_stats("op").success_rate == 0


@pytest.fixture
def monitor(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(memory_store, "_memory_store", None)
    monkeypatch.setattr(SystemMonitor, "_check_gpu_availability", lambda self: False)
    return SystemMonitor(update_interval=60)


def test_memory_observer_never_creates_or_repairs_files(monitor, tmp_path):
    path = tmp_path / "data/memory.json"
    assert monitor._get_memory_store_metrics()["entries"] == 0
    assert not path.exists()
    path.parent.mkdir(exist_ok=True)
    path.write_text("invalid")
    assert monitor._get_memory_store_metrics()["entries"] == 0
    assert path.read_text() == "invalid"
    assert list(path.parent.iterdir()) == [path]


def test_memory_observer_notices_atomic_replacements_and_deletion(monitor, tmp_path):
    path = tmp_path / "data/memory.json"
    path.parent.mkdir()
    path.write_text(json.dumps({"notes": [{"text": "first"}]}))
    assert monitor._get_memory_store_metrics()["notes"] == 1
    replacement = path.with_suffix(".new")
    replacement.write_text(json.dumps({"notes": [], "domains": [{"value": "example.org"}]}))
    stamp = path.stat().st_mtime_ns
    os.utime(replacement, ns=(stamp, stamp))
    replacement.replace(path)
    assert monitor._get_memory_store_metrics()["domains"] == 1
    path.unlink()
    assert monitor._get_memory_store_metrics()["entries"] == 0
    assert not path.exists()


def test_monitor_stop_interrupts_interval_and_restart_uses_one_worker(monitor, monkeypatch):
    collected = Event()
    collect = Mock(side_effect=lambda: collected.set())
    monkeypatch.setattr(monitor, "_collect_metrics", collect)
    for _ in range(2):
        collected.clear()
        monitor.start()
        thread = monitor._thread
        monitor.start()
        assert monitor._thread is thread
        assert collected.wait(2)
        monitor.stop()
        assert not thread.is_alive()
    assert collect.call_count == 2


def test_failed_shutdown_does_not_discard_replacement_monitor(monkeypatch):
    from utils.singleton import lazy_singleton

    monitor = lazy_singleton(Mock)
    monkeypatch.setattr(integration, "get_system_monitor", monitor)
    original = monitor()
    replacements = []

    def restart():
        replacements.append(monitor())
        raise RuntimeError("stop failed")

    original.stop.side_effect = restart
    with pytest.raises(RuntimeError, match="stop failed"):
        integration.shutdown_monitoring()
    assert monitor.peek() is replacements[0]
    assert monitor.peek() is not original


def test_cpu_is_sampled_once_and_overall_is_the_core_mean(monitor, monkeypatch):
    from core.health import system_monitor

    calls = []

    def cpu_percent(interval=None, percpu=False):
        calls.append((interval, percpu))
        return [10.0, 20.0, 40.1]

    monkeypatch.setattr(system_monitor.psutil, "cpu_percent", cpu_percent)
    metrics = monitor._collect_metrics()
    assert calls == [(0.1, True)]  # one blocking window, not two
    assert metrics.cpu_per_core == [10.0, 20.0, 40.1]
    assert metrics.cpu_percent == 23.4 and isinstance(metrics.cpu_percent, float)
