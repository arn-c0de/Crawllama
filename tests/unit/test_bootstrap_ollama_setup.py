"""First-run Ollama setup: entering another Ollama URL when the default is unreachable."""
import json

import pytest

from cli import bootstrap


@pytest.fixture(autouse=True)
def _restore_logger_levels():
    """_handle_unavailable_ollama silences these loggers; don't leak that into later tests."""
    import logging
    loggers = [logging.getLogger(name) for name in ("crawllama", "tenacity")]
    levels = [lg.level for lg in loggers]
    yield
    for lg, level in zip(loggers, levels, strict=True):
        lg.setLevel(level)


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


class _Resp:
    def __init__(self, payload=None, status=200):
        self._payload, self.status_code = payload, status
        self.content = b"x"

    def close(self):
        pass

    def json(self):
        return self._payload

    def raise_for_status(self):
        if self.status_code >= 400:
            raise RuntimeError(self.status_code)


def _fake_requests(monkeypatch, running, post_status=200):
    from core.ollama_http import OllamaSession

    posts = []
    monkeypatch.setattr(OllamaSession, "get", lambda self, url, timeout: _Resp({"models": running}))

    def post(self, url, json, timeout):
        posts.append((url, json))
        return _Resp({"done": True}, status=post_status)

    monkeypatch.setattr(OllamaSession, "post", post)
    return posts


def test_stop_unloads_loaded_model(monkeypatch):
    posts = _fake_requests(monkeypatch, [{"name": "llama3.1:8b", "model": "llama3.1:8b"}])
    bootstrap.stop_ollama_model({"llm": {"base_url": "http://h:11434/", "model": "llama3.1:8b"}})
    assert posts == [("http://h:11434/api/generate", {"model": "llama3.1:8b", "keep_alive": 0})]


def test_stop_matches_implicit_latest_tag(monkeypatch):
    posts = _fake_requests(monkeypatch, [{"name": "mistral:latest"}])
    bootstrap.stop_ollama_model({"llm": {"model": "mistral"}})
    assert len(posts) == 1


def test_stop_skips_model_that_is_not_loaded(monkeypatch):
    posts = _fake_requests(monkeypatch, [{"name": "qwen3:8b"}])
    bootstrap.stop_ollama_model({"llm": {"model": "llama3.1:8b"}})
    assert posts == []


def test_stop_reports_unreachable_ollama(monkeypatch):
    import requests

    from core.ollama_http import OllamaSession

    def boom(*a, **k):
        raise requests.ConnectionError("refused")

    monkeypatch.setattr(OllamaSession, "get", boom)
    with pytest.raises(bootstrap.CrawllamaException) as exc:
        bootstrap.stop_ollama_model({"llm": {"model": "llama3.1:8b"}})
    assert exc.value.exit_code == 1


def test_stop_reports_failed_unload(monkeypatch):
    _fake_requests(monkeypatch, [{"name": "llama3.1:8b"}], post_status=500)
    with pytest.raises(bootstrap.CrawllamaException):
        bootstrap.stop_ollama_model({"llm": {"model": "llama3.1:8b"}})


def test_stop_ignores_cloud_provider(monkeypatch):
    posts = _fake_requests(monkeypatch, [])
    bootstrap.stop_ollama_model({"llm": {"provider": "openai", "model": "gpt-4o-mini"}})
    assert posts == []
