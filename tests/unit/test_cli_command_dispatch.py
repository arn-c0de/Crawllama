"""Slash command dispatch: what each command reports and which loop signal it returns."""
from types import SimpleNamespace

import pytest

from cli import commands
from core.memory.store import MemoryStore, use_memory_store
from utils.private_files import RevisionConflict


class _Agent:
    """The parts of SearchAgent the commands use."""

    def __init__(self, *, save=True, load=True, conflict=False, history=(), cache=None, config=None):
        self.session = SimpleNamespace(
            conversation_history=list(history), last_search_results=[], save_conflict=conflict,
            session_file="data/session.json", last_full_response=None,
        )
        self.cache = cache
        self.config = config or {}
        self._save, self._load = save, load
        self.saved = 0

    def save_session(self):
        self.saved += 1
        return self._save

    def load_session(self):
        return self._load

    def clear_memory(self):
        return 0

    def clear_session(self, clear_memory=False):
        return {"conversation_entries": 2, "search_results": 3, "cache_files": 7, "memory_entries": 4 if clear_memory else 0}


def _run(agent, command, capsys):
    signal = commands._handle_interactive_command(agent, command)
    return signal, capsys.readouterr().out.replace("\n", " ")


@pytest.fixture
def confirm(monkeypatch):
    def answer(*values):
        it = iter(values)
        monkeypatch.setattr(commands, "confirm", lambda *a, **k: next(it))
    return answer


def test_exit_and_quit_leave_the_loop_in_any_case(capsys):
    assert _run(_Agent(), "EXIT", capsys)[0] == "exit"
    assert _run(_Agent(), "quit", capsys)[0] == "exit"


def test_help_for_a_command_ignores_case_and_slash_and_names_an_unknown_one(capsys):
    signal, out = _run(_Agent(), "help /Model", capsys)
    assert signal == "handled" and "/model - Show installed models" in out
    signal, out = _run(_Agent(), "hilfe nonsense", capsys)
    assert signal == "handled" and "No command /nonsense" in out


def test_plain_question_is_not_a_command(monkeypatch, capsys):
    monkeypatch.setattr(commands, "run_plugin_command", lambda query: False)
    assert commands._handle_interactive_command(_Agent(), "what is python") is None


def test_save_reports_success_conflict_and_failure_differently(capsys):
    signal, out = _run(_Agent(history=[{"query": "q", "response": "r"}]), "save", capsys)
    assert signal == "handled" and "Session saved" in out and "1 conversation entries" in out
    assert "data/session.json" in out

    _, out = _run(_Agent(save=False, conflict=True), "save", capsys)
    assert "Session changed or is busy" in out and "Error saving session" not in out

    _, out = _run(_Agent(save=False), "save", capsys)
    assert "Error saving session" in out and "Session saved" not in out


def test_load_without_a_saved_session_says_the_conversation_is_unchanged(capsys):
    _, out = _run(_Agent(load=False), "load", capsys)
    assert "No readable saved session found" in out and "Session loaded" not in out
    _, out = _run(_Agent(), "load", capsys)
    assert "Session loaded" in out


@pytest.mark.parametrize("command", ["clear", "clear-all", "clear-memory", "load", "stats"])
@pytest.mark.parametrize("error,message", [
    (RevisionConflict("session changed"), "Session changed or is busy"),
    (PermissionError("read-only"), "Check file permissions"),
])
def test_command_that_hits_a_file_error_keeps_the_prompt_alive(monkeypatch, capsys, command, error, message):
    agent = _Agent()

    def fail(*args, **kwargs):
        raise error

    agent.clear_session = agent.clear_memory = agent.load_session = agent.get_stats = fail
    monkeypatch.setattr(commands.console, "clear", lambda: None)
    signal, out = _run(agent, command, capsys)
    assert signal == "handled" and message in out


def test_clear_mentions_memory_only_when_entries_were_removed(monkeypatch, capsys):
    monkeypatch.setattr(commands.console, "clear", lambda: None)
    _, out = _run(_Agent(), "clear", capsys)
    assert "2 conversation entries deleted" in out and "7 cache files deleted" in out
    assert "memory entries" not in out

    agent = _Agent()
    agent.clear_session = lambda clear_memory=False: {
        "conversation_entries": 0, "search_results": 0, "cache_files": 0, "memory_entries": 5,
    }
    assert "5 memory entries deleted" in _run(agent, "clear", capsys)[1]


def test_clear_memory_tells_an_empty_store_from_a_cleared_one(capsys):
    assert "already empty" in _run(_Agent(), "clear-memory", capsys)[1]
    agent = _Agent()
    agent.clear_memory = lambda: 3
    assert "3 entries removed" in _run(agent, "memory-clear", capsys)[1]


def test_clear_all_empties_the_configured_cache_of_an_agent_without_one(tmp_path, monkeypatch, capsys):
    from core.cache import CacheManager

    monkeypatch.setattr(commands.console, "clear", lambda: None)
    config = {"paths": {"cache_dir": str(tmp_path / "cache")}}
    CacheManager.from_config(config).set("query", "answer")

    _, out = _run(_Agent(config=config), "clear-all", capsys)
    assert "Cache cleared: 1 files deleted" in out and "Memory Store cleared: 4 entries deleted" in out
    assert CacheManager.from_config(config).get("query") is None

    # an agent with its own cache already cleared it with the session
    _, out = _run(_Agent(cache=SimpleNamespace(clear=lambda: pytest.fail("cleared twice"))), "clear-all", capsys)
    assert "Cache cleared: 7 files deleted" in out


def test_clear_cache_uses_the_agents_own_cache(capsys):
    agent = _Agent(cache=SimpleNamespace(clear=lambda: 9))
    assert "Cache cleared: 9 files deleted" in _run(agent, "clear-cache", capsys)[1]


def test_restart_proceeds_after_saving_or_when_saving_is_declined(confirm, capsys):
    agent = _Agent()
    confirm(True)
    assert _run(agent, "restart", capsys)[0] == "restart" and agent.saved == 1

    unsaved = _Agent(save=False)
    confirm(False)
    assert _run(unsaved, "restart", capsys)[0] == "restart" and unsaved.saved == 0


def test_export_report_without_an_answer_explains_why(capsys):
    signal, out = _run(_Agent(), "export-report txt", capsys)
    assert signal == "handled" and "Export failed: No report available" in out


def test_export_memory_reports_written_files_and_nonempty_categories(tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    memory = MemoryStore(str(tmp_path / "memory.json"))
    memory.remember_email("a@corp.example")
    with use_memory_store(lambda: memory):
        signal, out = _run(_Agent(), "speichere ab", capsys)
    assert signal == "handled" and "Memory exported" in out and "Total entries: 1" in out
    assert "emails: 1" in out and "phones" not in out
    assert len(list((tmp_path / "data" / "exports").iterdir())) == 2


def test_export_memory_failure_shows_the_reason(monkeypatch, capsys):
    failing = SimpleNamespace(export_memory_snapshot=lambda: {"success": False, "error": "disk full"})
    with use_memory_store(lambda: failing):
        _, out = _run(_Agent(), "export", capsys)
    assert "Error exporting: disk full" in out and "Memory exported" not in out


def test_settings_restart_signal_only_after_a_confirmed_restart(monkeypatch, capsys):
    monkeypatch.setattr(commands, "_cmd_settings", lambda agent: "RESTART")
    assert commands._handle_interactive_command(_Agent(), "settings") == "restart"
    monkeypatch.setattr(commands, "_cmd_settings", lambda agent: None)
    assert commands._handle_interactive_command(_Agent(), "settings") == "handled"


def test_model_overview_marks_the_active_model_and_reports_listing_errors(monkeypatch, capsys):
    agent = _Agent(config={"llm": {"provider": "ollama", "model": "demo"}})
    monkeypatch.setattr(commands, "fetch_local_ollama_models", lambda config: (["other:1b", "demo:latest"], ""))
    signal, out = _run(agent, "model", capsys)
    assert signal == "handled" and "* demo:latest" in out and "* other:1b" not in out

    monkeypatch.setattr(commands, "fetch_local_ollama_models", lambda config: ([], "Could not reach Ollama"))
    assert "Could not list models: Could not reach Ollama" in _run(agent, "model", capsys)[1]

    monkeypatch.setattr(commands, "fetch_local_ollama_models", lambda config: ([], ""))
    assert "No Ollama models installed" in _run(agent, "model", capsys)[1]


def test_plugin_failure_does_not_remove_the_builtin_commands_from_completion(monkeypatch):
    def broken():
        raise RuntimeError("plugin registry corrupt")

    monkeypatch.setattr("core.plugins.get_plugin_manager", broken)
    assert commands.get_command_names() == sorted(commands.COMMAND_DESCRIPTIONS)


def test_plugin_commands_are_completed_but_never_rename_a_builtin(monkeypatch):
    manager = SimpleNamespace(get_all_commands=lambda: {"weather": object(), "help": object()})
    monkeypatch.setattr("core.plugins.get_plugin_manager", lambda: manager)
    descriptions = commands.get_command_descriptions()
    assert descriptions["weather"] == "Plugin command"
    assert descriptions["help"] == commands.COMMAND_DESCRIPTIONS["help"]
