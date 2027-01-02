"""API startup refuses unsafe configurations; optional components and settings changes fail soft."""
import asyncio
import json
import runpy
import sys
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from api import agent_reload, app_config, runtime, startup
from utils.config_file import ConfigConflict
from utils.tor_mode import TorUnavailableError


@pytest.fixture
def no_bind_host(monkeypatch):
    for name in ("CRAWLLAMA_HOST", "HOST", "UVICORN_HOST"):
        monkeypatch.delenv(name, raising=False)


def test_api_launcher_keeps_chats_on_one_worker(monkeypatch):
    run = Mock()
    monkeypatch.setattr("uvicorn.run", run)
    monkeypatch.setattr(sys, "argv", ["app.py"])
    monkeypatch.setenv("WEB_CONCURRENCY", "4")

    runpy.run_module("app", run_name="__main__")

    run.assert_called_once()
    assert run.call_args.kwargs["workers"] == 1


# --- DEV_MODE and secrets ------------------------------------------------------

@pytest.mark.parametrize("variable", ["CRAWLLAMA_HOST", "HOST", "UVICORN_HOST"])
@pytest.mark.parametrize("host", ["0.0.0.0", "::", "192.168.1.20", "api.corp.example", " 10.0.0.5 "])
def test_dev_mode_refuses_a_network_reachable_bind_host(no_bind_host, monkeypatch, variable, host):
    monkeypatch.setenv(variable, host)
    with pytest.raises(RuntimeError, match="non-loopback"):
        startup._enforce_dev_mode_loopback_only(True)
    startup._enforce_dev_mode_loopback_only(False)  # with authentication on, any host is fine


@pytest.mark.parametrize("host", [None, "127.0.0.1", "127.8.9.1", "::1", "localhost", " LOCALHOST "])
def test_dev_mode_is_allowed_on_loopback(no_bind_host, monkeypatch, host):
    if host is not None:
        monkeypatch.setenv("HOST", host)
    startup._enforce_dev_mode_loopback_only(True)


def test_the_applications_own_host_setting_decides_over_generic_ones(no_bind_host, monkeypatch):
    monkeypatch.setenv("HOST", "127.0.0.1")
    monkeypatch.setenv("CRAWLLAMA_HOST", "0.0.0.0")
    with pytest.raises(RuntimeError, match="non-loopback"):
        startup._enforce_dev_mode_loopback_only(True)


def test_temporary_rate_limit_secret_is_only_accepted_in_dev_mode(monkeypatch):
    monkeypatch.setattr(startup, "RATE_LIMIT_SECRET_EPHEMERAL", True)
    with pytest.raises(RuntimeError, match="RATE_LIMIT_SECRET is required"):
        startup._enforce_persistent_rate_limit_secret(dev_mode=False)
    startup._enforce_persistent_rate_limit_secret(dev_mode=True)
    monkeypatch.setattr(startup, "RATE_LIMIT_SECRET_EPHEMERAL", False)
    startup._enforce_persistent_rate_limit_secret(dev_mode=False)


@pytest.fixture
def preflight(monkeypatch, no_bind_host):
    """startup() with Tor and Redis checks passing; records whether components were built."""
    built = []
    monkeypatch.setattr(startup, "require_local_redis", lambda url, tor_required=False: None)
    monkeypatch.setattr(startup, "initialize_tor_mode", lambda config: SimpleNamespace(enabled=False))
    monkeypatch.setattr(startup, "_initialize_components", lambda: built.append("components"))
    monkeypatch.setattr(startup, "_grant_bootstrap_admin_role", lambda: built.append("admin role"))
    monkeypatch.setattr(startup, "RATE_LIMIT_SECRET_EPHEMERAL", False)
    monkeypatch.setenv("CRAWLLAMA_API_KEY", "test-bootstrap-key-0000000000000000")
    monkeypatch.setenv("RATE_LIMIT_SECRET", "test-rate-limit-secret-000000000000")
    monkeypatch.delenv("SECURITY_STRICT_MODE", raising=False)

    def run():
        app = SimpleNamespace(state=SimpleNamespace())
        asyncio.run(startup.startup(app))
        return app

    return run, built


def test_startup_with_valid_settings_grants_the_admin_role_then_builds_components(preflight):
    run, built = preflight
    app = run()
    assert built == ["admin role", "components"]
    assert app.state.started_monotonic > 0


def test_dev_mode_startup_skips_the_bootstrap_role(preflight, monkeypatch):
    run, built = preflight
    monkeypatch.setenv("CRAWLLAMA_DEV_MODE", "true")
    run()
    assert built == ["components"]


@pytest.mark.parametrize("environment,message", [
    ({"CRAWLLAMA_DEV_MODE": "true", "HOST": "0.0.0.0"}, "non-loopback"),
    ({"CRAWLLAMA_API_KEY": "your_secure_api_key_here_min_32_chars"}, "unique, generated key"),
    ({"SECURITY_STRICT_MODE": "true", "RATE_LIMIT_SECRET": "short"}, "strict mode"),
])
def test_unsafe_configuration_stops_startup_before_any_component_exists(preflight, monkeypatch, environment, message):
    run, built = preflight
    for name, value in environment.items():
        monkeypatch.setenv(name, value)
    with pytest.raises(RuntimeError, match=message):
        run()
    assert built == []


def test_unreachable_tor_network_stops_startup(preflight, monkeypatch):
    run, built = preflight

    def unreachable(config):
        raise TorUnavailableError("no circuit")

    monkeypatch.setattr(startup, "initialize_tor_mode", unreachable)
    with pytest.raises(TorUnavailableError):
        run()
    assert built == []


# --- optional components ---------------------------------------------------------

def test_redis_rate_limiter_falls_back_to_memory_when_redis_is_down(monkeypatch):
    urls = []

    class Limiter:
        def __init__(self, redis_url):
            urls.append(redis_url)
            if "down" in redis_url:
                raise ConnectionError("refused")

    monkeypatch.setattr(startup, "RedisRateLimiter", Limiter)
    monkeypatch.delenv("SECURITY_STRICT_MODE", raising=False)

    monkeypatch.setenv("REDIS_URL", "redis://down.example:6379/0")
    assert startup._create_redis_rate_limiter() is None
    monkeypatch.setenv("REDIS_URL", "")  # explicitly disabled: not even tried
    assert startup._create_redis_rate_limiter() is None
    monkeypatch.delenv("REDIS_URL")
    assert isinstance(startup._create_redis_rate_limiter(), Limiter)
    assert urls == ["redis://down.example:6379/0", startup.DEFAULT_REDIS_URL]


def test_broken_optional_components_leave_the_api_in_degraded_mode(monkeypatch):
    def broken(*args, **kwargs):
        raise RuntimeError("component unavailable")

    for name in ("get_health_monitoring", "get_memory_store", "SearchAgent", "create_multihop_agent", "build_adaptive_system"):
        monkeypatch.setattr(startup, name, broken)

    assert startup._create_health_monitoring() == (None, None)
    assert startup._create_memory_store() is None
    assert startup._create_standard_agent() is None
    assert startup._create_multihop_agent() is None
    assert startup._create_adaptive_system(None, None, None) == (None, None)


def test_working_component_is_returned_as_built(monkeypatch):
    monitor, tracker = object(), object()
    monkeypatch.setattr(startup, "get_health_monitoring", lambda: (monitor, tracker))
    assert startup._create_health_monitoring() == (monitor, tracker)


# --- settings changes inside the running API -----------------------------------------

@pytest.fixture
def config_file(tmp_path, monkeypatch):
    path = tmp_path / "config.json"
    content = {"llm": {"provider": "ollama", "model": "llama3.1:8b", "temperature": 0.7}, "rag": {"top_k": 3}}
    path.write_text(json.dumps(content))
    before = dict(app_config.config)
    monkeypatch.setattr(agent_reload, "CONFIG_PATH", str(path))
    monkeypatch.setattr(app_config, "CONFIG_LOADED_FROM_FILE", True)
    app_config.config.clear()
    app_config.config.update(json.loads(json.dumps(content)))
    yield path
    app_config.config.clear()
    app_config.config.update(before)


def test_settings_without_restart_reach_the_file_and_the_live_config(config_file):
    live = app_config.config
    agent_reload.apply_settings({"rag": {"top_k": 5}, "search": {"max_results": 7}}, restart=False)

    saved = json.loads(config_file.read_text())
    assert saved["rag"]["top_k"] == 5 and saved["search"] == {"max_results": 7}  # a missing section is created
    assert saved["llm"]["temperature"] == 0.7
    assert app_config.config is live and live["rag"]["top_k"] == 5 and live["search"]["max_results"] == 7


@pytest.mark.parametrize("content", ["{ not json", "[]", json.dumps({"rag": "off"})])
def test_unusable_config_file_is_reported_as_a_conflict_and_left_alone(config_file, content):
    config_file.write_text(content)
    with pytest.raises(ConfigConflict):
        agent_reload.apply_settings({"rag": {"top_k": 5}}, restart=False)
    assert config_file.read_text() == content
    assert app_config.config["rag"]["top_k"] == 3


def test_invalid_value_changes_neither_file_nor_live_config(config_file):
    before = config_file.read_text()
    with pytest.raises(ValueError, match="positive integer"):
        agent_reload.apply_settings({"llm": {"temperature": 0.1}, "rag": {"top_k": 0}}, restart=False)
    assert config_file.read_text() == before and app_config.config["llm"]["temperature"] == 0.7


def test_restart_swaps_in_the_new_agents_and_retires_the_old_ones(config_file, monkeypatch):
    old = [object(), object(), object()]
    new = [object(), object(), object(), object()]
    released = []
    for name, value in zip(("agent", "multihop_agent", "adaptive_query_processor"), old, strict=True):
        monkeypatch.setattr(runtime, name, value)
    monkeypatch.setattr(runtime, "adaptive_manager", None)
    monkeypatch.setattr(app_config, "CONFIG_LOADED_FROM_FILE", False)
    monkeypatch.setattr(agent_reload, "_build_agents", lambda: tuple(new))
    monkeypatch.setattr(agent_reload, "release_agents", lambda *agents, replacement=(): released.append((agents, replacement)))

    config_file.write_text(json.dumps({"llm": {"provider": "ollama", "model": "edited:1b"}}))
    agent_reload.restart_agents()

    assert (runtime.agent, runtime.multihop_agent, runtime.adaptive_manager, runtime.adaptive_query_processor) == tuple(new)
    assert released == [(tuple(old), (new[0], new[1], new[3]))]
    assert app_config.config == {"llm": {"provider": "ollama", "model": "edited:1b"}}
    assert app_config.CONFIG_LOADED_FROM_FILE is True


def test_failed_restart_keeps_the_old_agents_and_the_old_live_config(config_file, monkeypatch):
    old_agent = object()
    monkeypatch.setattr(runtime, "agent", old_agent)
    config_file.write_text("{ broken")
    with pytest.raises(agent_reload.RestartFailed):
        agent_reload.restart_agents()
    assert runtime.agent is old_agent
    assert app_config.config["llm"]["model"] == "llama3.1:8b"


def test_rollback_that_cannot_read_the_file_is_reported_as_such(config_file, monkeypatch):
    def fail_and_damage_the_file():
        config_file.write_text("{ truncated by a full disk")
        raise RuntimeError("no model")

    monkeypatch.setattr(agent_reload, "_build_agents", fail_and_damage_the_file)
    with pytest.raises(agent_reload.SettingsRollbackFailed):
        agent_reload.apply_settings({"llm": {"temperature": 0.2}}, restart=True)
    assert app_config.config["llm"]["temperature"] == 0.7
