"""CLI web-search policy across startup, queries and restarts."""
from unittest.mock import Mock

import pytest

import main


@pytest.mark.parametrize("query", ["Compare A and B in detail", "source 2", "<summarize", "site:example.org"])
def test_no_web_bypasses_adaptive_and_tool_routes(query):
    agent = Mock(enable_web=False)
    processor = Mock()
    result = main._route_query(agent, processor, query)
    agent.query.assert_called_once_with(query, use_tools=False)
    processor.process_query.assert_not_called()
    assert result["strategy"]["use_tools"] is False
    assert result["strategy"]["use_multihop"] is False


def test_web_enabled_still_uses_adaptive():
    agent = Mock(enable_web=True)
    agent.tools_flow.check_company_osint_intent.return_value = False
    processor = Mock()
    main._route_query(agent, processor, "Compare A and B in detail")
    processor.process_query.assert_called_once_with(
        query="Compare A and B in detail", force_complexity=None, enable_escalation=True,
    )


@pytest.mark.parametrize("interactive", [True, False])
def test_no_web_startup_and_restart_skip_multihop(monkeypatch, interactive):
    query = "Explain photosynthesis"
    monkeypatch.setattr(main.sys, "argv", ["main.py", "--no-web"] + ([] if interactive else [query]))
    for name in (
        "load_dotenv", "_require_config_file", "set_session_config", "_configure_logging",
        "_initialize_tor_mode_or_exit", "_run_startup_checks", "_clean_cache_on_startup",
        "load_cli_plugins", "shutdown_cli_plugins", "restart_cli_plugins",
    ):
        monkeypatch.setattr(main, name, Mock())
    monkeypatch.setattr(main, "_load_runtime_config", lambda args: {})
    monkeypatch.setattr(main, "_create_multihop_agent", Mock(side_effect=AssertionError))
    monkeypatch.setattr(main, "_ensure_osint_terms_accepted", Mock(side_effect=AssertionError))
    agent = Mock(enable_web=False, config={})
    agent.query.return_value = "answer"
    factory = Mock(return_value=agent)
    monkeypatch.setattr(main, "SearchAgent", factory)
    monkeypatch.setattr(main, "read_user_input", Mock(side_effect=["/restart", query, "/exit"]))
    monkeypatch.setattr(main, "_handle_interactive_command", lambda agent, command: command)

    main.main()

    assert factory.call_count == (2 if interactive else 1)
    assert all(call.kwargs["enable_web"] is False for call in factory.call_args_list)
    agent.query.assert_called_once_with(query, use_tools=False)
