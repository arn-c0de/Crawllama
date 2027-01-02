"""CLI maintenance commands and routing initialization."""
from unittest.mock import Mock

import pytest

import main


@pytest.fixture
def config(monkeypatch):
    cfg = {"paths": {"cache_dir": "local-cache"}}
    monkeypatch.setattr(main, "_load_runtime_config", lambda args: cfg)
    for name in (
        "load_dotenv", "_require_config_file", "set_session_config", "_configure_logging",
        "_initialize_tor_mode_or_exit", "_run_startup_checks", "_clean_cache_on_startup",
        "_create_search_agent", "_create_multihop_agent", "load_cli_plugins", "clear_configured_cache",
    ):
        monkeypatch.setattr(main, name, Mock())
    return cfg


def test_clear_cache_skips_network_and_agents(monkeypatch, config):
    monkeypatch.setattr(main.sys, "argv", ["main.py", "--clear-cache"])
    main.main()
    main.clear_configured_cache.assert_called_once_with(config)
    main._initialize_tor_mode_or_exit.assert_not_called()
    main._run_startup_checks.assert_not_called()
    main._create_search_agent.assert_not_called()
    main.load_cli_plugins.assert_not_called()


def test_stats_only_needs_search_agent(monkeypatch, config):
    monkeypatch.setattr(main.sys, "argv", ["main.py", "--stats"])
    agent = main._create_search_agent.return_value
    agent.get_stats.return_value = {"tools_available": 3}
    main.main()
    main._initialize_tor_mode_or_exit.assert_called_once_with(config)
    agent.get_stats.assert_called_once_with()
    main._create_multihop_agent.assert_not_called()
    main.load_cli_plugins.assert_not_called()


def test_missing_multihop_is_fatal_on_startup_but_recoverable_on_restart(config):
    main._create_multihop_agent.return_value = None
    agent = Mock(enable_web=True)
    with pytest.raises(main.CrawllamaException, match="MultiHopAgent initialization failed"):
        main._initialize_routing(config, agent)
    assert main._initialize_routing(config, agent, restart=True) == (None, None)


@pytest.mark.parametrize("routing_ready", [False, True])
def test_restart_publishes_global_services_only_after_routing(monkeypatch, tmp_path, routing_ready):
    from argparse import Namespace

    from core.agent.agent import health_checker

    fetch = Mock()
    register = Mock()
    monkeypatch.setattr(main.SearchAgent, "_configure_safe_fetcher", fetch)
    monkeypatch.setattr(main.SearchAgent, "_init_llm_and_context_manager", Mock())
    monkeypatch.setattr(health_checker, "register_check", register)

    def route(config, agent, restart):
        assert restart
        fetch.assert_not_called()
        register.assert_not_called()
        return Mock(), Mock() if routing_ready else None

    monkeypatch.setattr(main, "_initialize_routing", route)
    cfg = {"paths": {"session_file": tmp_path / "session.json"}, "cache": {"enabled": False}}
    args = Namespace(no_web=False, debug=False)
    if routing_ready:
        agent, _, _ = main._reinitialize_agents(cfg, args, require_adaptive=True)
        fetch.assert_called_once_with()
        register.assert_called_once_with("llm", agent._check_llm_health, cache_seconds=30)
    else:
        with pytest.raises(RuntimeError, match="Adaptive System"):
            main._reinitialize_agents(cfg, args, require_adaptive=True)
        fetch.assert_not_called()
        register.assert_not_called()


def test_importing_cli_defers_optional_engines():
    import subprocess
    import sys

    subprocess.run([sys.executable, "-c", """
import sys
import main
assert "core.langgraph_agent" not in sys.modules
assert "onnxruntime" not in sys.modules
"""], check=True, timeout=20)


def test_plugin_reload_failure_keeps_new_agents(monkeypatch, config):
    new_agent, multihop, adaptive = Mock(), Mock(), Mock()
    interactive = Mock(side_effect=["RESTART", "EXIT"])
    monkeypatch.setattr(main, "interactive_mode", interactive)
    monkeypatch.setattr(main, "_reinitialize_agents", Mock(return_value=(new_agent, multihop, adaptive)))
    monkeypatch.setattr(main, "restart_cli_plugins", Mock(side_effect=RuntimeError("plugin unavailable")))
    output = Mock()
    monkeypatch.setattr(main.console, "print", output)
    main._run_interactive_with_restart(Mock(), Mock(), None, None)
    interactive.assert_called_with(new_agent, adaptive, multihop)
    assert "plugin reload failed" in output.call_args.args[0]
