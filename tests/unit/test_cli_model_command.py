from types import SimpleNamespace
from unittest.mock import patch

from cli import commands


def _agent():
    return SimpleNamespace(config={"llm": {"provider": "ollama", "model": "a:1b"}})


def test_model_without_arg_lists_and_handles():
    agent = _agent()
    with patch.object(commands, "fetch_local_ollama_models", return_value=(["a:1b", "b:2b"], "")):
        assert commands._handle_interactive_command(agent, "model") == "handled"
    assert agent.config["llm"]["model"] == "a:1b"


def test_model_switch_saves_and_restarts():
    agent = _agent()
    with patch.object(commands, "fetch_local_ollama_models", return_value=(["a:1b", "b:2b"], "")), \
         patch.object(commands, "save_config") as save:
        assert commands._handle_interactive_command(agent, "model b:2b") == "restart"
    assert agent.config["llm"]["model"] == "b:2b"
    save.assert_called_once()


def test_model_switch_rejects_uninstalled():
    agent = _agent()
    with patch.object(commands, "fetch_local_ollama_models", return_value=(["a:1b"], "")), \
         patch.object(commands, "save_config") as save:
        assert commands._handle_interactive_command(agent, "model nope") == "handled"
    assert agent.config["llm"]["model"] == "a:1b"
    save.assert_not_called()


def test_unknown_command_hint_suggests_close_match(capsys):
    assert commands._report_unknown_command("hlep") is True
    assert "/help" in capsys.readouterr().out


def test_unknown_multiword_is_normal_query():
    assert commands._report_unknown_command("what is python") is False


def test_command_names_include_builtins():
    names = commands.get_command_names()
    assert "model" in names and "status" in names


def test_every_listed_command_is_dispatched():
    """Drift guard: each name in COMMAND_DESCRIPTIONS must be handled (not None)."""
    from unittest.mock import MagicMock

    handlers = [
        "_cmd_clear_session", "_cmd_show_stats", "show_context_status", "_clear_cache",
        "_cmd_clear_memory", "_cmd_clear_all", "_cmd_save_session", "_cmd_load_session",
        "_cmd_export_memory", "_cmd_export_report", "_cmd_settings", "_cmd_restart",
        "show_plugins", "_cmd_model", "_print_help",
    ]
    for name in commands.COMMAND_DESCRIPTIONS:
        with patch.multiple(commands, **{h: MagicMock(return_value=None) for h in handlers}):
            result = commands._handle_interactive_command(_agent(), name)
        assert result is not None, f"/{name} listed but not handled"


def test_help_text_mentions_every_command():
    from io import StringIO

    from rich.console import Console

    buf = StringIO()
    with patch.object(commands, "console", Console(file=buf, width=200)):
        commands._print_help()
    out = buf.getvalue()
    for name in commands.COMMAND_DESCRIPTIONS:
        assert f"/{name}" in out, f"/{name} missing from /help"


def test_bare_slash_lists_commands_instead_of_querying(capsys):
    assert commands._handle_interactive_command(_agent(), "") == "handled"
    assert "/status" in capsys.readouterr().out


def test_help_with_argument_describes_one_command(capsys):
    assert commands._handle_interactive_command(_agent(), "help model") == "handled"
    assert "/model" in capsys.readouterr().out
    assert commands._handle_interactive_command(_agent(), "help /nope") == "handled"
