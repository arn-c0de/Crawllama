"""Model discovery, startup retries and explicit unload without a live Ollama."""
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
import requests

from cli import bootstrap, commands, providers, startup_checks
from core.llm_client import OllamaClient
from core.model_registry import default_model_for, get_model_context_window
from core.ollama_http import InvalidEndpoint, OllamaSession, normalize_base_url


def reply(data, status=200):
    response = Mock(status_code=status)
    response.json.return_value = data
    if status >= 400:
        response.raise_for_status.side_effect = requests.HTTPError("sensitive detail", response=response)
    return response


@pytest.mark.parametrize("url", [
    None, 42, "file:///tmp/x", "http://", "http://host:0", "http://host:99999",
    "http://host:abc", "http://:80", "http://a b", "https://[::1", "http://x?secret",
    "https://x#fragment", "http://host\n", "https://x\\y",
])
def test_bad_address_rejected_consistently_before_network(url, monkeypatch):
    get = Mock(side_effect=AssertionError)
    monkeypatch.setattr(OllamaSession, "get", get)
    with pytest.raises(InvalidEndpoint):
        OllamaClient(base_url=url)
    models, message = bootstrap.fetch_local_ollama_models({"llm": {"base_url": url}})
    assert not models and "address" in message
    get.assert_not_called()


@pytest.mark.parametrize("url", ["http://[::1]:11434", "https://host/proxy", "http://host"])
def test_endpoint_prefix_and_ipv6_survive_normalization(url):
    assert normalize_base_url(url + "///") == url
    assert providers.ollama_base_url({"base_url": url}) == url


@pytest.mark.parametrize("payload", [[], {}, None, {"error": "private text", "models": []},
                                     {"models": "bad"}, {"models": [{}]}, {"models": [{"name": "[red]"}]}])
def test_bad_catalog_is_not_an_empty_installation(monkeypatch, payload):
    response = reply(payload)
    monkeypatch.setattr(OllamaSession, "get", Mock(return_value=response))
    result = bootstrap._check_ollama_connection({})
    assert not result["status"]
    assert "private" not in result["error_msg"]
    response.close.assert_called_once()


def test_startup_reuses_successful_tags_response(monkeypatch, tmp_path):
    import main

    response = reply({"models": [{"name": "demo:latest"}]})
    get = Mock(return_value=response)
    monkeypatch.setattr(OllamaSession, "get", get)
    monkeypatch.setattr(startup_checks, "_check_proxies", startup_checks._check_passed)
    monkeypatch.setattr(startup_checks, "_check_directories", lambda _: startup_checks._check_passed())
    config = {"llm": {"provider": "OLLAMA", "model": "demo"}}
    main._run_startup_checks(config, str(tmp_path / "config.json"))
    get.assert_called_once()
    response.close.assert_called_once()
    assert config["llm"]["model"] == "demo"


@pytest.mark.parametrize("status", [400, 401, 403, 404, 408, 429, 500, 503])
def test_startup_retries_only_temporary_http_failures(monkeypatch, status, capsys):
    first = reply({}, status)
    second = reply({"models": []})
    get = Mock(side_effect=[first, second])
    wait = Mock()
    monkeypatch.setattr(OllamaSession, "get", get)
    monkeypatch.setattr(startup_checks.time, "sleep", wait)
    result = bootstrap._check_ollama_connection({"base_url": "https://user:password@host"})
    first.close.assert_called_once()
    if status in {408, 429, 500, 503}:
        assert result["status"] and result["models"] == []
        second.close.assert_called_once()
        wait.assert_called_once()
    else:
        assert not result["status"] and str(status) in result["error_msg"]
        wait.assert_not_called()
        get.assert_called_once()
    output = capsys.readouterr().out
    assert "password" not in output and "sensitive detail" not in output


def test_invalid_json_is_closed_and_error_text_stays_private(monkeypatch):
    response = reply(None)
    response.json.side_effect = ValueError("private text")
    monkeypatch.setattr(OllamaSession, "get", Mock(return_value=response))
    models, message = bootstrap.fetch_local_ollama_models({})
    assert models == [] and "private text" not in message and "invalid" in message
    response.close.assert_called_once()


@pytest.mark.parametrize("payload", [{"done": False}, {"error": "private"}, {"done": "true"}, {}, []])
def test_unconfirmed_unload_never_reports_success(monkeypatch, payload):
    running = reply({"models": [{"name": "demo:latest"}]})
    failed = reply(payload)
    monkeypatch.setattr(OllamaSession, "get", Mock(return_value=running))
    monkeypatch.setattr(OllamaSession, "post", Mock(return_value=failed))
    with pytest.raises(bootstrap.CrawllamaException) as exc:
        bootstrap.stop_ollama_model({"llm": {"model": "demo"}})
    assert "private" not in str(exc.value)
    running.close.assert_called_once()
    failed.close.assert_called_once()


def test_stop_handles_alias_and_no_content_response(monkeypatch):
    running = reply({"models": [{"name": "alias", "model": "host:42/org/demo:latest"}]})
    unloaded = reply(None, 204)
    monkeypatch.setattr(OllamaSession, "get", Mock(return_value=running))
    monkeypatch.setattr(OllamaSession, "post", Mock(return_value=unloaded))
    bootstrap.stop_ollama_model({"llm": {"model": "host:42/org/demo"}})
    unloaded.json.assert_not_called()
    unloaded.close.assert_called_once()


@pytest.mark.parametrize("wanted", ["demo:latest", "demo", "../other", "x//y", "[bold]name", "a b"])
def test_model_alias_and_invalid_names_skip_discovery_and_save(monkeypatch, wanted):
    agent = SimpleNamespace(config={"llm": {"model": "demo"}})
    monkeypatch.setattr(commands, "fetch_local_ollama_models", Mock(side_effect=AssertionError))
    monkeypatch.setattr(commands, "save_config", Mock(side_effect=AssertionError))
    assert commands._cmd_model(agent, f"model {wanted}") is None


def test_empty_catalog_cannot_confirm_switch(monkeypatch):
    agent = SimpleNamespace(config={"llm": {"model": "a"}})
    monkeypatch.setattr(commands, "fetch_local_ollama_models", lambda _: ([], ""))
    monkeypatch.setattr(commands, "save_config", Mock(side_effect=AssertionError))
    assert commands._cmd_model(agent, "model b") is None
    assert agent.config["llm"]["model"] == "a"


def test_provider_case_and_whitespace_are_consistent():
    assert providers.configured_provider({"llm": {"provider": " GroQ "}}) == "groq"
    assert default_model_for(" GroQ ") == default_model_for("groq")
    assert get_model_context_window("unlisted", " GroQ ") == get_model_context_window("unlisted", "groq")
