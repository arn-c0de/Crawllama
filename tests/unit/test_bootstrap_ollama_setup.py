"""First-run Ollama setup: entering another Ollama URL when the default is unreachable."""
import json

import pytest

from cli import bootstrap


def _answers(monkeypatch, *values):
    """Feed Prompt.ask the given answers in order."""
    it = iter(values)
    monkeypatch.setattr(bootstrap.Prompt, "ask", lambda *a, **k: next(it))


def _reachable(urls):
    """Fake _check_ollama_connection: only the given base URLs answer."""
    def check(llm_config):
        return {"status": llm_config.get("base_url") in urls, "error_msg": ""}
    return check


def test_url_option_saves_only_base_url(tmp_path, monkeypatch):
    path = tmp_path / "config.json"
    path.write_text(json.dumps({"llm": {"provider": "ollama", "model": "qwen3:8b", "max_tokens": 2048}}))
    # In-memory config carries runtime changes that must not be written back.
    config = {"llm": {"provider": "ollama", "model": "cli-override", "max_tokens": 16000,
                      "base_url": "http://127.0.0.1:11434"}}

    monkeypatch.setattr(bootstrap, "_check_ollama_connection", _reachable({"http://10.0.0.5:11434"}))
    _answers(monkeypatch, "url", "http://10.0.0.5:11434/", "y")

    assert bootstrap._handle_unavailable_ollama(config, str(path)) is True
    assert config["llm"]["base_url"] == "http://10.0.0.5:11434"
    saved = json.loads(path.read_text())
    assert saved["llm"] == {"provider": "ollama", "model": "qwen3:8b", "max_tokens": 2048,
                            "base_url": "http://10.0.0.5:11434"}


def test_url_option_rejects_scheme_less_and_retries(tmp_path, monkeypatch):
    config = {"llm": {"base_url": "http://127.0.0.1:11434"}}
    monkeypatch.setattr(bootstrap, "_check_ollama_connection", _reachable({"http://good:11434"}))
    # invalid scheme -> asked again; unreachable -> retry; reachable -> session only
    _answers(monkeypatch, "url", "good:11434", "http://bad:11434", "y", "http://good:11434", "n")

    assert bootstrap._handle_unavailable_ollama(config, str(tmp_path / "missing.json")) is True
    assert config["llm"]["base_url"] == "http://good:11434"
    assert not (tmp_path / "missing.json").exists()


def test_url_option_give_up_continues_without_llm(monkeypatch):
    config = {"llm": {"base_url": "http://127.0.0.1:11434"}}
    monkeypatch.setattr(bootstrap, "_check_ollama_connection", _reachable(set()))
    _answers(monkeypatch, "url", "http://bad:11434", "n")

    assert bootstrap._handle_unavailable_ollama(config) is False
    assert config["llm"]["base_url"] == "http://127.0.0.1:11434"


def test_exit_is_default_choice(monkeypatch):
    seen = {}

    def ask(prompt, **kwargs):
        seen.update(kwargs)
        return kwargs["default"]

    monkeypatch.setattr(bootstrap.Prompt, "ask", ask)
    with pytest.raises(SystemExit):
        bootstrap._handle_unavailable_ollama({"llm": {}})
    assert seen["choices"] == ["url", "cloud", "no", "exit"]
