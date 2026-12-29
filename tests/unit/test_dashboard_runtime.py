"""Dashboard scheduling, session estimates and alert delivery."""
import json
from threading import Event
from unittest.mock import Mock

import pytest

from core.health.alert_system import AlertLevel, AlertRule, AlertSystem
from core.health.context_usage import estimate_context_usage
from core.health.rich_dashboard import RichHealthDashboard
from core.health.system_monitor import SystemMonitor
from utils.private_files import write_private_json


@pytest.fixture
def dashboard(tmp_path, monkeypatch):
    monkeypatch.setattr(SystemMonitor, "_check_gpu_availability", lambda self: False)
    return RichHealthDashboard(tmp_path)


@pytest.mark.parametrize("nested", [False, True])
def test_context_usage_reserves_space_using_agent_budget(tmp_path, nested):
    settings = {"model": "qwen3:8b", "max_tokens": 512, "context_window": 4096}
    config = tmp_path / "config.json"
    session = tmp_path / "session.json"
    write_private_json(config, {"llm": settings} if nested else settings)
    write_private_json(session, {
        "conversation_history": [{"query": "text", "response": "response"}],
        "last_search_results": [{"title": "test", "snippet": "text"}],
    })
    usage = estimate_context_usage(session, config)
    assert usage["max_tokens"] == 4096 - 512
    assert usage["total_tokens"] == 5
    assert usage["available_tokens"] == 4096 - 512 - 5
    assert usage["usage_percent"] == pytest.approx(500 / 3584)


def test_dashboard_reads_configured_session_only_on_change(dashboard, tmp_path, monkeypatch):
    write_private_json(tmp_path / "config.json", {"paths": {"session_file": "custom.json"}})
    session = tmp_path / "custom.json"
    write_private_json(session, {"conversation_history": [{"query": "text"}]})
    read = Mock(wraps=json.load)
    monkeypatch.setattr(json, "load", read)
    dashboard._load_context_data()
    assert dashboard._context_data["total_tokens"] == 1
    calls = read.call_count
    dashboard._load_context_data()
    assert read.call_count == calls
    write_private_json(session, {"conversation_history": [{"query": "texttext"}]})
    dashboard._load_context_data()
    assert dashboard._context_data["total_tokens"] == 2
    session.unlink()
    dashboard._load_context_data()
    assert dashboard._context_data is None


def test_dashboard_does_not_read_another_project_memory(dashboard, tmp_path):
    assert dashboard.system_monitor._memory_file == str(tmp_path / "data/memory.json")


def test_dashboard_schedules_one_check_and_discards_late_alerts(dashboard, monkeypatch):
    started, release = Event(), Event()

    def slow():
        started.set()
        assert release.wait(3)
        return {}

    check = Mock(side_effect=slow)
    notify = Mock()
    monkeypatch.setattr(dashboard.component_checker, "check_all", check)
    monkeypatch.setattr(dashboard.alert_system, "check_alerts", notify)
    try:
        dashboard._schedule_component_check()
        assert started.wait(1)
        thread = dashboard._update_thread
        dashboard._schedule_component_check()
        assert dashboard._update_thread is thread
        dashboard.stop()
    finally:
        release.set()
    thread.join(2)
    assert not thread.is_alive()
    check.assert_called_once()
    notify.assert_not_called()


def test_alert_callbacks_added_during_delivery_start_with_next_alert():
    alerts = AlertSystem()
    later = Mock()
    alerts.register_callback(lambda alert: alerts.register_callback(later))
    alerts._create_alert(AlertLevel.INFO, "test", "first")
    later.assert_not_called()
    alerts._create_alert(AlertLevel.INFO, "test", "second")
    later.assert_called_once()


def test_alert_rule_failures_do_not_consume_cooldown():
    rule = AlertRule("test", AlertLevel.ERROR)
    with pytest.raises(ValueError):
        rule._fire(True, Mock(side_effect=ValueError()))
    assert rule._fire(True, lambda: "retry") == "retry"


def test_rule_registered_during_check_waits_for_next_scan():
    alerts = AlertSystem()
    later = Mock(spec=AlertRule)
    later.check.return_value = None
    register = Mock(spec=AlertRule)
    register.check.side_effect = lambda _: alerts.add_rule(later)
    alerts.add_rule(register)
    alerts.check_alerts({})
    later.check.assert_not_called()
    alerts.check_alerts({})
    later.check.assert_called_once()


def test_failing_alert_callbacks_do_not_print_private_data(capsys, caplog):
    alerts = AlertSystem()
    alerts.register_callback(Mock(side_effect=RuntimeError("private content")))
    receiver = Mock()
    alerts.register_callback(receiver)
    alerts._create_alert(AlertLevel.WARNING, "component", "message")
    receiver.assert_called_once()
    assert "private content" not in capsys.readouterr().out + caplog.text
