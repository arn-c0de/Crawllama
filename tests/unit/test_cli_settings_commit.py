"""Interactive settings edits must stay separate from the running session until saved."""
import json
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from cli import bootstrap, commands, ollama, settings_editor
from cli import config as cli_config
from tools.ollama_embeddings import OllamaEncoder
from tools.rag_search import EmbeddingUnavailable


@pytest.fixture
def session(tmp_path, monkeypatch):
    path = tmp_path / "custom.json"
    path.write_text(json.dumps({"llm": {"model": "stored", "temperature": 0.1}}))
    monkeypatch.setattr(cli_config, "_session", cli_config.SessionConfig())
    bootstrap.set_session_config(str(path), "temporary")
    agent = SimpleNamespace(config=cli_config.load_config(str(path)))
    cli_config.apply_model_override(agent.config)
    monkeypatch.setattr(commands, "fetch_local_ollama_models", lambda _: ([], "offline"))
    monkeypatch.setattr(commands, "show_settings", Mock())
    return agent, path


def edit_temperature(config):
    config["llm"]["temperature"] = 0.8
    return config


def test_cancel_discards_nested_edits(session, monkeypatch):
    agent, path = session
    monkeypatch.setattr(commands, "edit_settings", edit_temperature)
    monkeypatch.setattr(commands, "confirm", Mock(side_effect=[True, False]))
    assert commands._cmd_settings(agent) is None
    assert agent.config["llm"]["temperature"] == 0.1
    assert json.loads(path.read_text())["llm"]["temperature"] == 0.1


@pytest.mark.parametrize("command", ["model selected", "settings"])
def test_failed_write_preserves_session_and_override(session, monkeypatch, command):
    agent, path = session
    original = path.read_bytes()
    monkeypatch.setattr(commands, "confirm", Mock(return_value=True))
    monkeypatch.setattr(commands, "edit_settings", lambda _: {"llm": {"model": "selected"}})
    monkeypatch.setattr(cli_config, "private_file_writer", Mock(side_effect=PermissionError))
    assert commands._handle_interactive_command(agent, command) == "handled"
    assert not bootstrap.model_override_cleared()
    assert agent.config["llm"]["model"] == "temporary"
    assert path.read_bytes() == original


@pytest.mark.parametrize("stored", [{}, {"model": "edited elsewhere", "timeout": 9}])
def test_save_merges_only_changed_keys_into_current_file(session, monkeypatch, stored):
    agent, path = session
    path.write_text(json.dumps({"llm": stored, "custom": {"leave": True}}))
    monkeypatch.setattr(commands, "edit_settings", edit_temperature)
    monkeypatch.setattr(commands, "confirm", Mock(side_effect=[True, True, False]))
    assert commands._cmd_settings(agent) is None
    assert json.loads(path.read_text()) == {"llm": {**stored, "temperature": 0.8}, "custom": {"leave": True}}
    assert agent.config["llm"] == {"model": "temporary", "temperature": 0.8}
    assert not bootstrap.model_override_cleared()


def test_explicit_model_change_ends_override_after_save(session):
    agent, path = session
    assert commands._cmd_model(agent, "model selected") == "restart"
    assert bootstrap.model_override_cleared()
    assert json.loads(path.read_text())["llm"]["model"] == "selected"


@pytest.mark.parametrize("raw", ["{", "null", "[]", '{"llm":false}'])
def test_unreadable_or_incompatible_config_is_never_overwritten(session, raw):
    agent, path = session
    path.write_text(raw)
    assert commands._cmd_model(agent, "model selected") is None
    assert path.read_text() == raw
    assert not bootstrap.model_override_cleared()


@pytest.mark.parametrize("raw", ["nan", "inf", "-Infinity", "1e500"])
def test_numeric_settings_require_finite_values(session, raw, monkeypatch):
    _, path = session
    assert settings_editor.InputValidator._validate_number(raw, float, None, None) is None
    monkeypatch.setattr(settings_editor.Prompt, "ask", lambda *args, **kwargs: raw)
    section = {"seconds": 2}
    settings_editor._edit_number(section, settings_editor.Setting("seconds", "Timeout", default=2.0, silent=True))
    assert section["seconds"] == 2
    before = path.read_bytes()
    assert not bootstrap.save_config({"bad": float(raw)}, str(path))
    assert path.read_bytes() == before


def test_missing_search_section_can_be_edited(monkeypatch):
    monkeypatch.setattr(settings_editor.Prompt, "ask", Mock(side_effect=["7", "us-en"]))
    config = {}
    settings_editor._edit_category(config, settings_editor._CATEGORIES["search"])
    assert config == {"search": {"max_results": 7, "region": "us-en"}}


def test_provider_change_offers_new_provider_default(monkeypatch):
    config = {"llm": {"provider": "ollama", "model": "qwen3:8b"}}

    def choose(prompt, **kwargs):
        return "groq" if "LLM Provider" in prompt else kwargs["default"]

    monkeypatch.setattr(settings_editor.Prompt, "ask", choose)
    settings_editor._edit_category(config, settings_editor._CATEGORIES["llm"])
    assert config["llm"]["model"] == settings_editor.PROVIDERS["groq"].default_model


@pytest.mark.parametrize("name", ["openai/gpt-oss-20b", "org/name:latest", "host:1234/namespace/model"])
def test_settings_accept_namespaced_models(name, monkeypatch):
    config = {"llm": {"provider": "groq"}}
    monkeypatch.setattr(settings_editor.Prompt, "ask", lambda *args, **kwargs: name)
    settings_editor._edit_llm_model(config)
    assert config["llm"]["model"] == name


@pytest.mark.parametrize("name", ["../model", "org//model", "/model", "model/", "model\n"])
def test_settings_reject_invalid_model_components(name):
    assert not settings_editor.InputValidator.validate_model_name(name)


def test_list_models_keeps_valid_names_when_some_entries_are_incomplete(monkeypatch):
    payload = {"models": [None, {"name": None}, {"name": "  A "}, {"model": "B"}, {"name": "A"}]}
    monkeypatch.setattr(ollama, "_ollama_get_json", lambda *args: payload)
    assert bootstrap.fetch_local_ollama_models({}) == (["A", "B"], "")


def test_catalog_tolerates_missing_details(monkeypatch):
    payload = {"models": [None, {"name": " A ", "size": 5, "capabilities": ["vision", 1]}, {"model": "B", "size": "x"}]}
    monkeypatch.setattr(ollama, "_ollama_get_json", lambda *args: payload)
    assert ollama.ollama_catalog({}) == (
        {"A": {"size": 5, "capabilities": ["vision"]}, "B": {"size": None, "capabilities": []}}, "")
    monkeypatch.setattr(ollama, "_ollama_get_json", lambda *args: {"models": None})
    assert ollama.ollama_catalog({})[0] == {}


def test_registry_port_is_not_a_model_tag():
    assert ollama.with_default_tag("host:1234/org/model") == "host:1234/org/model:latest"
    assert ollama.with_default_tag("host:1234/org/model:v2") == "host:1234/org/model:v2"


@pytest.mark.parametrize("concurrent", ["other", None])
def test_model_flag_does_not_hide_concurrent_changes(session, concurrent):
    agent, path = session
    stored = {"llm": {"model": concurrent, "temperature": 0.1}}
    path.write_text(json.dumps(stored))
    assert commands._cmd_model(agent, "model selected") is None
    assert not bootstrap.model_override_cleared()
    assert agent.config["llm"]["model"] == "temporary"
    assert json.loads(path.read_text()) == stored


def test_model_flag_allows_an_identical_concurrent_choice(session):
    agent, path = session
    path.write_text(json.dumps({"llm": {"model": "selected", "timeout": 12}}))
    assert commands._cmd_model(agent, "model selected") == "restart"
    assert json.loads(path.read_text())["llm"] == {"model": "selected", "timeout": 12}
    assert bootstrap.model_override_cleared()


def test_override_preserves_a_missing_model_as_distinct_from_null(session):
    agent, path = session
    agent.config = {"llm": {}}
    cli_config.apply_model_override(agent.config)
    path.write_text(json.dumps({"llm": {"model": None}}))
    assert commands._cmd_model(agent, "model selected") is None
    assert json.loads(path.read_text())["llm"] == {"model": None}


@pytest.mark.parametrize(("stored", "answer", "error", "expected", "tested"), [
    ("", "multi", None, "multi", True),
    ("", "missing", EmbeddingUnavailable, "", True),
    ("old", "missing", EmbeddingUnavailable, "old", True),
    ("old", "../model", None, "old", False),
    ("old", "built-in", None, "", False),
    ("old", "old", None, "old", False),
])
def test_embedding_model_is_tested_before_it_is_stored(stored, answer, error, expected, tested, monkeypatch):
    encode = Mock(side_effect=error, return_value=[[1.0]])
    monkeypatch.setattr(OllamaEncoder, "__call__", encode)
    monkeypatch.setattr(settings_editor.Prompt, "ask", lambda *args, **kwargs: answer)
    config = {"rag": {"ollama_embedding_model": stored}}
    settings_editor._edit_embedding_model(config)
    assert config == {"rag": {"ollama_embedding_model": expected}}
    assert encode.called == tested
