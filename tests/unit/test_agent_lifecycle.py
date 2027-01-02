"""Client ownership, session continuity and concurrent health probes."""
import gc
import weakref
from argparse import Namespace
from concurrent.futures import ThreadPoolExecutor
from threading import Event
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

import main
from cli import commands
from core import agent_runtime, bootstrap, llm_client
from core.agent.session import SessionManager
from core.cloud_llm_client import OpenAIClient
from core.robustness import HealthCheck


def group():
    agent = SimpleNamespace(llm=Mock(), config={"model": "active"}, session=None)
    reasoning = SimpleNamespace(llm=Mock())
    processor = SimpleNamespace(adaptive_manager=SimpleNamespace(llm=agent.llm))
    return agent, reasoning, processor


def test_retired_group_preserves_clients_used_by_replacement():
    old = group()
    new = group()
    new[1].llm = old[1].llm
    agent_runtime.release_agents(*old, replacement=new)
    old[0].llm.close.assert_called_once()
    old[1].llm.close.assert_not_called()
    agent_runtime.release_agents(*new)
    new[0].llm.close.assert_called_once()
    new[1].llm.close.assert_called_once()


def test_cleanup_failure_is_private_and_does_not_skip_other_clients(caplog):
    agent, reasoning, processor = group()
    agent.llm.close.side_effect = RuntimeError("private detail")
    processor.adaptive_manager.llm = Mock()
    agent_runtime.release_agents(agent, reasoning, processor)
    reasoning.llm.close.assert_called_once()
    processor.adaptive_manager.llm.close.assert_called_once()
    assert "private detail" not in caplog.text


@pytest.mark.parametrize("shared", [True, False])
def test_failed_classifier_setup_only_closes_owned_client(monkeypatch, shared):
    config = {}
    agent = SimpleNamespace(config=config if shared else {}, llm=Mock())
    extra = Mock()
    monkeypatch.setattr("core.cloud_llm_client.create_llm_client_from_config", lambda _: extra)
    monkeypatch.setattr("core.adaptive_integration.initialize_adaptive_system", Mock(side_effect=RuntimeError))
    with pytest.raises(RuntimeError):
        bootstrap.build_adaptive_system(config, agent, None)
    agent.llm.close.assert_not_called()
    assert extra.close.call_count == int(not shared)


def test_partial_search_agent_releases_client(tmp_path, monkeypatch):
    client = Mock()
    monkeypatch.setattr(main.SearchAgent, "_init_llm_and_context_manager", lambda self: setattr(self, "llm", client))
    monkeypatch.setattr(main.SearchAgent, "_init_tools", Mock(side_effect=RuntimeError("tool failure")))
    with pytest.raises(RuntimeError, match="tool failure"):
        main.SearchAgent({"cache": {"enabled": False}, "paths": {"session_file": tmp_path / "session"}})
    client.close.assert_called_once()


def test_partial_multihop_releases_client(monkeypatch):
    from core import langgraph_agent

    client = Mock()
    monkeypatch.setattr(langgraph_agent, "create_budgeted_llm_client", lambda _: (client, "ollama", "m", 100, 25))
    monkeypatch.setattr(langgraph_agent, "get_text_cleaner", Mock(side_effect=RuntimeError("tokenizer")))
    with pytest.raises(RuntimeError, match="tokenizer"):
        langgraph_agent.MultiHopReasoningAgent({})
    client.close.assert_called_once()


def test_failed_activation_closes_both_staged_clients(monkeypatch):
    agent, reasoning, processor = group()
    agent.activate_runtime = Mock(side_effect=RuntimeError("activation"))
    monkeypatch.setattr(main, "_new_search_agent", Mock(return_value=agent))
    monkeypatch.setattr(main, "_initialize_routing", Mock(return_value=(reasoning, processor)))
    with pytest.raises(RuntimeError, match="activation"):
        main._reinitialize_agents({}, Namespace())
    agent.llm.close.assert_called_once()
    reasoning.llm.close.assert_called_once()


def test_restart_failure_keeps_original_config_and_clients_until_exit(monkeypatch):
    old = group()
    new = group()
    seen = []
    registry_config = old[0].config

    def interact(agent, processor, reasoning):
        seen.append(agent)
        if len(seen) == 1:
            agent.config.update({"model": "pending", "search": {"region": "de-de"}})
            return "RESTART"
        if len(seen) == 2:
            assert agent.config is registry_config
            assert agent.config == {"model": "active"}
            agent.llm.close.assert_not_called()
            return "RESTART"
        old[0].llm.close.assert_called_once()
        old[1].llm.close.assert_called_once()
        agent.llm.close.assert_not_called()
        raise KeyboardInterrupt

    monkeypatch.setattr(main, "interactive_mode", interact)
    monkeypatch.setattr(main, "_load_runtime_config", lambda _: {})
    monkeypatch.setattr(main, "_reinitialize_agents", Mock(side_effect=[RuntimeError(), new]))
    monkeypatch.setattr(main, "restart_cli_plugins", Mock())
    with pytest.raises(KeyboardInterrupt):
        main._run_interactive_with_restart(Namespace(), *old)
    assert seen == [old[0], old[0], new[0]]
    new[0].llm.close.assert_called_once()
    new[1].llm.close.assert_called_once()


@pytest.mark.parametrize("change", ["unchanged", "namespace", "revision", "history"])
def test_full_answer_matches_only_the_original_snapshot(tmp_path, change):
    path = tmp_path / "session.json"
    old = SessionManager(path)
    old.record_history("question", "answer with private tail", 6)
    assert old.save()
    assert "private tail" not in path.read_text()
    if change == "revision":
        other = SessionManager(path)
        assert other.load() and other.save()
    new = SessionManager(path)
    assert new.load()
    if change == "namespace":
        new.cache_namespace = "other"
    if change == "history":
        new.conversation_history.clear()
    new.inherit_export_text(old)
    assert new.last_full_response == (old.last_full_response if change == "unchanged" else "")


def test_manual_restart_aborted_after_failed_save(monkeypatch):
    agent = Mock()
    agent.save_session.return_value = False
    monkeypatch.setattr(commands, "confirm", lambda _: True)
    assert commands._handle_interactive_command(agent, "restart") == "handled"


def test_replaced_probe_cannot_publish_into_successor():
    checker = HealthCheck()
    entered, finish = Event(), Event()

    def slow():
        entered.set()
        finish.wait(3)
        return False

    checker.register_check("llm", slow)
    with ThreadPoolExecutor(max_workers=1) as pool:
        old = pool.submit(checker.is_healthy, "llm")
        try:
            assert entered.wait(2)
            checker.register_check("llm", lambda: True)
            assert checker.is_healthy("llm")
        finally:
            finish.set()
        assert old.result() is False
    assert checker.is_healthy("llm")


def test_only_current_owner_can_unregister_health_callback():
    checker = HealthCheck()

    class Owner:
        def ping(self):
            return True

    old, new = Owner(), Owner()
    checker.register_check("llm", old.ping)
    checker.register_check("llm", new.ping)
    checker.unregister_check("llm", owner=old)
    assert checker.get_status() == {"llm": True}
    checker.unregister_check("llm", owner=new)
    assert checker.get_status() == {}


def test_parallel_health_probes_reuse_result():
    checker = HealthCheck()
    probe = Mock(return_value=True)
    checker.register_check("llm", probe)
    with ThreadPoolExecutor(max_workers=8) as pool:
        assert all(pool.map(checker.is_healthy, ["llm"] * 32))
    probe.assert_called_once()


def test_api_shutdown_unloads_used_models(monkeypatch):
    from api import startup

    monkeypatch.setattr(startup, "shutdown_plugins", Mock())
    monkeypatch.setattr(startup, "shutdown_monitoring", Mock())
    unload = Mock()
    monkeypatch.setattr(llm_client, "_pending_unloads", {})
    monkeypatch.setattr(llm_client, "unload_model", unload)
    llm_client.set_exit_unload("http://box:1", "m", True)
    startup._shutdown_components()
    llm_client.unload_used_models()  # the atexit handler finds nothing left
    unload.assert_called_once()
    assert unload.call_args.args[1:] == ("http://box:1", "m")


def test_pending_unload_does_not_pin_closed_client(monkeypatch):
    monkeypatch.setattr(llm_client, "_pending_unloads", {})
    client = llm_client.OllamaClient(unload_on_exit=True)
    client.session = Mock()
    client._post("generate", {})
    ref = weakref.ref(client)
    client.close()
    client.session.close.assert_called_once()
    del client
    gc.collect()
    assert ref() is None
    assert len(llm_client._pending_unloads) == 1


def test_cloud_close_releases_sdk():
    client = OpenAIClient.__new__(OpenAIClient)
    client.client = Mock()
    client.close()
    client.client.close.assert_called_once()


def test_api_shutdown_releases_clients_and_removes_references(monkeypatch):
    from api import runtime, startup

    agent, reasoning, processor = group()
    for name in ("redis_rate_limiter", "system_monitor", "performance_tracker", "sessions", "memory_store"):
        monkeypatch.setattr(runtime, name, None)
    monkeypatch.setattr(runtime, "agent", agent)
    monkeypatch.setattr(runtime, "multihop_agent", reasoning)
    monkeypatch.setattr(runtime, "adaptive_query_processor", processor)
    monkeypatch.setattr(runtime, "adaptive_manager", processor.adaptive_manager)
    monkeypatch.setattr(startup, "shutdown_plugins", Mock())
    monkeypatch.setattr(startup, "shutdown_monitoring", Mock())
    startup._shutdown_components()
    startup._shutdown_components()
    assert runtime.agent is runtime.multihop_agent is runtime.adaptive_query_processor is None
    agent.llm.close.assert_called_once()
    reasoning.llm.close.assert_called_once()


@pytest.mark.parametrize("stage", ["stats", "routing", "plugins", "query"])
def test_cli_cleanup_after_each_startup_stage(monkeypatch, stage):
    agent, reasoning, processor = group()
    agent.enable_web = True
    agent.get_stats = Mock(return_value={})
    args = ["main.py", "--stats"] if stage == "stats" else ["main.py", "question"]
    monkeypatch.setattr(main.sys, "argv", args)
    for name in (
        "load_dotenv", "_require_config_file", "set_session_config", "_configure_logging",
        "_initialize_tor_mode_or_exit", "_run_startup_checks", "_clean_cache_on_startup",
        "load_cli_plugins", "shutdown_cli_plugins", "_load_runtime_config",
    ):
        monkeypatch.setattr(main, name, Mock())
    monkeypatch.setattr(main, "_create_search_agent", Mock(return_value=agent))
    monkeypatch.setattr(main, "_create_multihop_agent", Mock(return_value=reasoning))
    monkeypatch.setattr(main, "_create_adaptive_processor", Mock(return_value=processor))
    monkeypatch.setattr(main, "direct_query_mode", Mock())
    monitor = Mock()
    monkeypatch.setattr("core.health.shutdown_monitoring", monitor)
    if stage == "stats":
        main.main()
    else:
        failing = {"routing": main._create_adaptive_processor, "plugins": main.load_cli_plugins,
                   "query": main.direct_query_mode}[stage]
        failing.side_effect = RuntimeError(stage)
        with pytest.raises(RuntimeError, match=stage):
            main.main()
    agent.llm.close.assert_called_once()
    assert reasoning.llm.close.call_count == int(stage != "stats")
    assert monitor.call_count == int(stage != "stats")
    assert main.shutdown_cli_plugins.call_count == int(stage in {"plugins", "query"})


@pytest.mark.asyncio
async def test_partial_api_startup_closes_acquired_resources(monkeypatch):
    from api import runtime, startup

    for name in ("redis_rate_limiter", "system_monitor", "performance_tracker", "sessions", "memory_store",
                 "agent", "multihop_agent", "adaptive_manager", "adaptive_query_processor"):
        monkeypatch.setattr(runtime, name, None)
    for name in ("_enforce_dev_mode_loopback_only", "_enforce_persistent_rate_limit_secret",
                 "validate_security_configuration", "shutdown_plugins", "shutdown_monitoring"):
        monkeypatch.setattr(startup, name, Mock())
    monkeypatch.setattr(startup, "initialize_tor_mode", lambda _: SimpleNamespace(enabled=False))
    monkeypatch.setattr(startup, "is_dev_mode", lambda: True)
    agent, _, _ = group()
    limiter = Mock()
    monkeypatch.setattr(startup, "_create_redis_rate_limiter", lambda: limiter)
    monkeypatch.setattr(startup, "_create_health_monitoring", lambda: (None, None))
    monkeypatch.setattr(startup, "_create_memory_store", lambda: None)
    monkeypatch.setattr(startup, "_create_standard_agent", lambda: agent)
    monkeypatch.setattr(startup, "PrincipalSessions", Mock(side_effect=RuntimeError("session storage")))
    with pytest.raises(RuntimeError, match="session storage"):
        await startup.startup(SimpleNamespace(state=SimpleNamespace()))
    agent.llm.close.assert_called_once()
    limiter.close.assert_called_once()
    assert runtime.agent is runtime.redis_rate_limiter is None
