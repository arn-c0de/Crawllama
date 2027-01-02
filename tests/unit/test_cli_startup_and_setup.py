"""CLI startup checks, first-run provider setup, context display and slash completion."""
import json
import logging
from types import SimpleNamespace

import pytest

from cli import bootstrap, context_display, startup_checks
from cli.errors import CrawllamaException
from core.memory.store import MemoryStore, use_memory_store


def _answers(monkeypatch, *values):
    """Feed every prompt (Prompt.ask and y/n confirmations) the given answers in order."""
    it = iter(values)
    monkeypatch.setattr("rich.prompt.Prompt.ask", lambda *a, **k: next(it))
    return it


@pytest.fixture(autouse=True)
def _restore_logger_levels():
    loggers = [logging.getLogger(name) for name in ("crawllama", "tenacity")]
    levels = [lg.level for lg in loggers]
    yield
    for lg, level in zip(loggers, levels, strict=True):
        lg.setLevel(level)


# --- startup checks ----------------------------------------------------------

@pytest.fixture
def quiet_environment(monkeypatch, tmp_path):
    """No Tor mode, no proxy variables, data directories under tmp_path."""
    monkeypatch.setattr("utils.tor_mode.get_tor_config", lambda: None)
    monkeypatch.setattr("utils.proxy_validator.getproxies", dict)
    return {"paths": {
        "cache_dir": str(tmp_path / "cache"), "embeddings_dir": str(tmp_path / "emb"), "logs_dir": str(tmp_path / "logs"),
    }}


def test_cloud_provider_without_api_key_fails_the_check_and_names_the_variable(quiet_environment, monkeypatch):
    monkeypatch.delenv("GROQ_API_KEY", raising=False)
    monkeypatch.setattr(startup_checks, "installed_models", lambda _: pytest.fail("Ollama probed for a cloud provider"))
    results = startup_checks.startup_check({**quiet_environment, "llm": {"provider": "Groq"}})

    assert "ollama" not in results
    assert results["groq"]["status"] is False and "GROQ_API_KEY" in results["groq"]["error_msg"]
    assert results["directories"]["status"] is True and results["proxy"]["status"] is True


def test_cloud_provider_with_api_key_passes_without_contacting_anything(quiet_environment, monkeypatch, tmp_path):
    monkeypatch.setenv("OPENAI_API_KEY", "sk-test")
    results = startup_checks.startup_check({**quiet_environment, "llm": {"provider": "openai"}})
    assert results["openai"] == {"status": True, "error_msg": ""}
    assert all((tmp_path / name).is_dir() for name in ("cache", "emb", "logs"))


def test_uncreatable_data_directory_is_reported_by_name(quiet_environment, monkeypatch, tmp_path):
    monkeypatch.setenv("OPENAI_API_KEY", "sk-test")
    blocker = tmp_path / "file"
    blocker.write_text("not a directory")
    config = {"llm": {"provider": "openai"}, "paths": {**quiet_environment["paths"], "logs_dir": str(blocker / "logs")}}

    result = startup_checks.startup_check(config)["directories"]
    assert result["status"] is False
    assert str(blocker / "logs") in result["error_msg"] and str(tmp_path / "cache") not in result["error_msg"]


def test_ollama_models_of_the_startup_probe_are_handed_on(quiet_environment, monkeypatch):
    monkeypatch.setattr(startup_checks, "installed_models", lambda llm: ["demo:latest"])
    result = startup_checks.startup_check({**quiet_environment, "llm": {"provider": "ollama"}})["ollama"]
    assert result == {"status": True, "error_msg": "", "models": ["demo:latest"]}


class _Validator:
    def __init__(self, proxies, results=None):
        self.proxies, self.results = proxies, results

    def is_configured(self):
        return bool(self.proxies)

    def validate_proxies(self):
        if self.results is None:
            pytest.fail("proxies were validated")
        return self.results


@pytest.mark.parametrize("results,passed", [
    ({"http": True, "https": True}, True),
    ({"http": True, "https": False}, False),
])
def test_one_failing_proxy_fails_the_proxy_check(monkeypatch, results, passed):
    monkeypatch.setattr("utils.tor_mode.get_tor_config", lambda: None)
    monkeypatch.setattr(
        "utils.proxy_validator.ProxyValidator.load_from_env", lambda: _Validator({"http": "http://p:1"}, results)
    )
    result = startup_checks._check_proxies()
    assert result["status"] is passed
    assert bool(result["error_msg"]) is not passed


def test_active_tor_mode_skips_the_regular_proxy_validation(monkeypatch, capsys):
    tor = SimpleNamespace(proxy_url="socks5h://127.0.0.1:9050")
    monkeypatch.setattr("utils.tor_mode.get_tor_config", lambda: tor)
    monkeypatch.setattr(
        "utils.proxy_validator.ProxyValidator.load_from_env", lambda: _Validator({"http": "socks5h://127.0.0.1:9050"})
    )
    assert startup_checks._check_proxies()["status"] is True
    assert "Tor mode active" in capsys.readouterr().out


def test_failed_tor_startup_refuses_to_run(monkeypatch):
    from utils.tor_mode import TorUnavailableError

    def unreachable(config):
        raise TorUnavailableError("circuit not established")

    monkeypatch.setattr("utils.tor_mode.initialize_tor_mode", unreachable)
    with pytest.raises(CrawllamaException) as refused:
        startup_checks._initialize_tor_mode_or_exit({"tor": {"enabled": True}})
    assert refused.value.exit_code == 1 and "circuit not established" in refused.value.message


def test_disabled_tor_mode_starts_silently(monkeypatch, capsys):
    monkeypatch.setattr("utils.tor_mode.initialize_tor_mode", lambda config: SimpleNamespace(enabled=False))
    startup_checks._initialize_tor_mode_or_exit({})
    assert capsys.readouterr().out == ""


# --- first-run setup -----------------------------------------------------------

def test_missing_config_file_exits_even_without_a_terminal(tmp_path, monkeypatch, capsys):
    present = tmp_path / "config.json"
    present.write_text("{}")
    bootstrap._require_config_file(str(present))  # returns

    closed_stdin = SimpleNamespace(readline=lambda: (_ for _ in ()).throw(OSError("stdin closed")))
    monkeypatch.setattr(bootstrap.sys, "stdin", closed_stdin)
    with pytest.raises(SystemExit) as stopped:
        bootstrap._require_config_file(str(tmp_path / "absent.json"))
    assert stopped.value.code == 1
    assert "Setup Required" in capsys.readouterr().out
    with pytest.raises(SystemExit):
        bootstrap._require_config_file(str(tmp_path))  # a directory is not a config file


def test_debug_flag_overrides_the_configured_log_level(tmp_path, monkeypatch):
    seen = []
    monkeypatch.setattr(bootstrap.Logger, "configure", lambda **kwargs: seen.append(kwargs))
    log_file = str(tmp_path / "app.log")
    bootstrap._configure_logging({"logging": {"file": log_file, "level": "WARNING"}}, debug=False)
    bootstrap._configure_logging({"logging": {"file": log_file, "level": "WARNING"}}, debug=True)
    bootstrap._configure_logging({}, debug=False)
    assert [call["level"] for call in seen] == ["WARNING", "DEBUG", "INFO"]
    assert seen[0]["log_file"] == log_file and seen[2]["log_file"] == "logs/app.log"


def test_suggested_ollama_model_is_the_first_installed_one_or_the_default(monkeypatch, capsys):
    monkeypatch.setattr(bootstrap, "fetch_local_ollama_models", lambda config: (["mine:7b", "other:1b"], ""))
    assert bootstrap._suggest_default_model("ollama", {}) == "mine:7b"

    monkeypatch.setattr(bootstrap, "fetch_local_ollama_models", lambda config: ([], "E" * 500))
    capsys.readouterr()
    assert bootstrap._suggest_default_model("ollama", {}) == bootstrap.DEFAULT_OLLAMA_MODEL
    out = capsys.readouterr().out.replace("\n", "")
    assert "none detected" in out
    assert "E" * 120 in out and "E" * 121 not in out  # a long server error is cut


def test_switching_to_a_cloud_provider_saves_it_and_asks_for_a_restart(tmp_path, monkeypatch, capsys):
    path = tmp_path / "config.json"
    path.write_text(json.dumps({"llm": {"provider": "ollama", "model": "qwen3:8b"}, "kept": 1}))
    monkeypatch.setattr(bootstrap, "active_config_path", lambda: str(path))
    _answers(monkeypatch, "cloud", "groq", "some-groq-model", "y")

    with pytest.raises(SystemExit) as stopped:
        bootstrap._handle_unavailable_ollama({"llm": {"provider": "ollama", "model": "qwen3:8b"}}, str(path))
    assert stopped.value.code == 0
    saved = json.loads(path.read_text())
    assert saved["llm"]["provider"] == "groq" and saved["llm"]["model"] == "some-groq-model"
    assert saved["kept"] == 1
    assert "GROQ_API_KEY=" in capsys.readouterr().out  # the user is told which key to set


def test_declined_provider_switch_leaves_the_config_file_alone(tmp_path, monkeypatch):
    path = tmp_path / "config.json"
    original = json.dumps({"llm": {"provider": "ollama", "model": "qwen3:8b"}})
    path.write_text(original)
    monkeypatch.setattr(bootstrap, "active_config_path", lambda: str(path))
    _answers(monkeypatch, "openai", "gpt-4o-mini", "n")

    with pytest.raises(SystemExit) as stopped:
        bootstrap._configure_provider_interactively({"llm": {"provider": "ollama", "model": "qwen3:8b"}})
    assert stopped.value.code == 0 and path.read_text() == original


def test_provider_switch_that_cannot_be_saved_exits_with_an_error(tmp_path, monkeypatch):
    monkeypatch.setattr(bootstrap, "active_config_path", lambda: str(tmp_path / "missing" / "config.json"))
    _answers(monkeypatch, "openai", "gpt-4o-mini", "y")
    with pytest.raises(SystemExit) as stopped:
        bootstrap._configure_provider_interactively({"llm": {"provider": "ollama"}})
    assert stopped.value.code == 1


def test_continuing_without_llm_restores_the_log_levels(monkeypatch, capsys):
    app_logger = logging.getLogger("crawllama")
    app_logger.setLevel(logging.INFO)
    _answers(monkeypatch, "no")

    assert bootstrap._handle_unavailable_ollama({"llm": {}}) is False
    assert app_logger.level == logging.INFO
    assert "Continuing without working LLM" in capsys.readouterr().out


def test_log_levels_are_restored_when_the_user_exits(monkeypatch):
    app_logger = logging.getLogger("crawllama")
    app_logger.setLevel(logging.INFO)
    _answers(monkeypatch, "exit")
    with pytest.raises(SystemExit) as stopped:
        bootstrap._handle_unavailable_ollama({"llm": {}})
    assert stopped.value.code == 0 and app_logger.level == logging.INFO


# --- installed-model check -------------------------------------------------------

def _tty(monkeypatch, interactive):
    monkeypatch.setattr(bootstrap.sys, "stdin", SimpleNamespace(isatty=lambda: interactive))


def test_scripted_run_falls_back_to_an_installed_model_without_saving(tmp_path, monkeypatch):
    _tty(monkeypatch, False)
    monkeypatch.setattr(bootstrap.Prompt, "ask", lambda *a, **k: pytest.fail("prompted in a scripted run"))
    config = {"llm": {"model": "never-pulled:8b"}}
    path = tmp_path / "config.json"

    bootstrap._verify_ollama_model_installed(config, str(path), ["first:1b", "second:2b"])
    assert config["llm"]["model"] == "first:1b" and not path.exists()


@pytest.mark.parametrize("configured,installed", [
    ("llama3.1", ["llama3.1:latest"]),
    ("llama3.1:latest", ["llama3.1"]),
    ("qwen3:8b", ["other:1b", "qwen3:8b"]),
])
def test_installed_model_is_kept_also_with_an_implicit_latest_tag(monkeypatch, configured, installed):
    _tty(monkeypatch, False)
    config = {"llm": {"model": configured}}
    bootstrap._verify_ollama_model_installed(config, "config.json", installed)
    assert config["llm"]["model"] == configured


def test_unreadable_model_catalog_keeps_the_configured_model(monkeypatch, capsys):
    _tty(monkeypatch, False)
    monkeypatch.setattr(bootstrap, "fetch_local_ollama_models", lambda config: ([], "Ollama returned HTTP 500"))
    config = {"llm": {"model": "qwen3:8b"}}
    bootstrap._verify_ollama_model_installed(config, "config.json")
    out = capsys.readouterr().out
    assert config["llm"]["model"] == "qwen3:8b"
    assert "Could not check installed models" in out and "No Ollama models installed" not in out


def test_empty_ollama_installation_suggests_pulling_the_configured_model(monkeypatch, capsys):
    _tty(monkeypatch, False)
    config = {"llm": {"model": "qwen3:8b"}}
    bootstrap._verify_ollama_model_installed(config, "config.json", [])
    assert config["llm"]["model"] == "qwen3:8b"
    assert "ollama pull qwen3:8b" in capsys.readouterr().out


def test_invalid_configured_model_name_is_not_echoed_as_a_pull_command(monkeypatch, capsys):
    _tty(monkeypatch, False)
    config = {"llm": {"model": "x; rm -rf ~"}}
    bootstrap._verify_ollama_model_installed(config, "config.json", [])
    out = capsys.readouterr().out
    assert "rm -rf" not in out and f"ollama pull {bootstrap.DEFAULT_OLLAMA_MODEL}" in out


@pytest.mark.parametrize("save,expected_model", [("y", "second:2b"), ("n", "configured:1b")])
def test_interactive_model_choice_is_saved_only_on_request(tmp_path, monkeypatch, save, expected_model):
    _tty(monkeypatch, True)
    path = tmp_path / "config.json"
    path.write_text(json.dumps({"llm": {"model": "configured:1b", "max_tokens": 2048}}))
    config = {"llm": {"model": "configured:1b", "max_tokens": 16000}}
    _answers(monkeypatch, "second:2b", save)

    bootstrap._verify_ollama_model_installed(config, str(path), ["first:1b", "second:2b"])
    assert config["llm"]["model"] == "second:2b"
    # only the model is written; the runtime token limit stays out of the file
    assert json.loads(path.read_text())["llm"] == {"model": expected_model, "max_tokens": 2048}


# --- cache maintenance -------------------------------------------------------------

def _cache_config(tmp_path, **cache):
    return {"paths": {"cache_dir": str(tmp_path / "cache")}, "cache": cache}


def test_startup_cache_cleanup_keeps_fresh_entries_unless_configured_to_clear(tmp_path, capsys):
    from core.cache import CacheManager

    config = _cache_config(tmp_path)
    CacheManager.from_config(config).set("query", {"answer": 1})

    bootstrap._clean_cache_on_startup(config)
    assert CacheManager.from_config(config).get("query") == {"answer": 1}
    assert "No expired cache entries found" in capsys.readouterr().out

    bootstrap._clean_cache_on_startup(_cache_config(tmp_path, clear_on_startup=True))
    assert CacheManager.from_config(config).get("query") is None
    assert "Cache cleared: 1 files deleted" in capsys.readouterr().out


def test_startup_cache_cleanup_removes_expired_entries(tmp_path, capsys):
    from core.cache import CacheManager

    CacheManager.from_config(_cache_config(tmp_path)).set("query", {"answer": 1})
    bootstrap._clean_cache_on_startup(_cache_config(tmp_path, ttl_hours=0))
    assert "Expired cache cleared: 1 files deleted" in capsys.readouterr().out
    assert not any((tmp_path / "cache").rglob("*.json"))


# --- /context ------------------------------------------------------------------------

def _context_agent(history=(), results=(), query="", budget=1000):
    return SimpleNamespace(
        context_manager=SimpleNamespace(prompt_budget=budget, estimate_tokens=lambda text: len(text.split())),
        session=SimpleNamespace(
            conversation_history=list(history), last_search_results=list(results),
            last_search_query=query, max_history=10,
        ),
    )


def test_context_status_counts_history_and_result_tokens(tmp_path, capsys):
    agent = _context_agent(
        history=[{"query": "one two", "response": "three four five"}, {"query": "six"}],
        results=[{"title": "t1 t2", "snippet": "s1 s2"}, "not a result", {"title": "only"}],
        query="q" * 80,
        budget=100,
    )
    memory = MemoryStore(str(tmp_path / "memory.json"))
    memory.remember_email("a@corp.example")
    memory.remember_domain("corp.example")
    with use_memory_store(lambda: memory):
        context_display.show_context_status(agent)
    out = capsys.readouterr().out

    assert context_display._count_session_tokens(agent) == (6, 5)
    assert "11.0%" in out and "89.0%" in out  # used and still available
    assert "Conversation Entries: 2/10" in out and "Saved Search Results: 3" in out
    assert f"'{'q' * 50}...'" in out and "q" * 51 not in out
    assert "Emails:      1" in out and "Domains:     1" in out and "Total:       2" in out


def test_context_status_survives_an_unreadable_memory_store_and_a_zero_budget(capsys):
    def no_store():
        raise OSError("memory file locked")

    with use_memory_store(no_store):
        context_display.show_context_status(_context_agent(budget=0))
    out = capsys.readouterr().out
    assert "Memory Store: Not available (memory file locked)" in out
    assert "Last Search" not in out


# --- slash completion ------------------------------------------------------------------

@pytest.fixture
def complete(monkeypatch):
    """Tab completion of the readline input (used when prompt_toolkit is not installed)."""
    from utils import cli_input

    if not hasattr(cli_input, "_readline_complete"):
        pytest.skip("prompt_toolkit input in use")
    monkeypatch.setattr("cli.commands.get_command_names", lambda: ["help", "stats", "status"])

    def matches(line):
        monkeypatch.setattr(cli_input.readline, "get_line_buffer", lambda: line)
        found = []
        while (match := cli_input._readline_complete(line, len(found))) is not None:
            found.append(match)
        return found

    return matches


def test_slash_prefix_completes_to_matching_commands(complete):
    assert complete("/ST") == ["/stats", "/status"]
    assert complete("/") == ["/help", "/stats", "/status"]


@pytest.mark.parametrize("line", ["status", "what is /status", "/status now", "/zzz"])
def test_ordinary_questions_and_command_arguments_are_not_completed(complete, line):
    assert complete(line) == []


def test_completion_stays_silent_when_the_command_table_is_unavailable(complete, monkeypatch):
    def broken():
        raise RuntimeError("commands not importable")

    monkeypatch.setattr("cli.commands.get_command_names", broken)
    assert complete("/st") == []


def test_prompt_colors_are_marked_as_zero_width_for_readline(complete):
    from utils import cli_input

    safe = cli_input._readline_safe_prompt("\n\033[1;36m❯\033[0m ")
    assert safe == "\n\001\033[1;36m\002❯\001\033[0m\002 "
