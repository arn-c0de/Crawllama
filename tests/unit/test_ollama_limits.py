"""Context windows above what an Ollama model supports."""
import logging
from unittest.mock import MagicMock

import pytest

from core import cloud_llm_client, ollama_limits
from core.prompt_budget import compute_token_budgets

read_limit = ollama_limits._read_limit  # before conftest.py replaces it


def _limit(monkeypatch, value):
    asked = []
    monkeypatch.setattr(ollama_limits, "_read_limit", lambda *key: asked.append(key) or value)
    return asked


def test_window_and_answer_length_follow_the_model(monkeypatch, caplog):
    asked = _limit(monkeypatch, 4096)
    config = {"context_window": 32768, "max_tokens": 18000}
    with caplog.at_level(logging.WARNING):
        assert compute_token_budgets(config, "ollama", "old:13b") == (4096, 1024, 1024)
    assert "supports 4096" in caplog.text
    compute_token_budgets(config, "ollama", "old:13b")
    assert len(asked) == 1  # known from now on


def test_smaller_windows_and_cloud_models_are_left_alone(monkeypatch):
    asked = _limit(monkeypatch, 131072)
    assert compute_token_budgets({"context_window": 8192, "max_tokens": 4096}, "ollama", "m")[:2] == (8192, 4096)
    compute_token_budgets({"context_window": 8192}, "openai", "gpt-x")
    assert len(asked) == 1


def test_client_gets_the_supported_window(monkeypatch):
    _limit(monkeypatch, 2048)
    client = cloud_llm_client.create_llm_client_from_config({"model": "m", "context_window": 32768, "max_tokens": 1900})
    assert (client.num_ctx, client.max_tokens) == (2048, 512)


def test_unreachable_server_keeps_the_configured_window(monkeypatch):
    asked = []

    def fail(*key):
        asked.append(key)
        raise ConnectionError

    monkeypatch.setattr(ollama_limits, "_read_limit", fail)
    assert [ollama_limits.supported_window(None, "m", 32768) for _ in range(2)] == [32768, 32768]
    assert len(asked) == 1  # not asked again right away


@pytest.mark.parametrize(("info", "expected"), [
    ({"general.architecture": "llama", "llama.context_length": 4096}, 4096),
    ({"general.architecture": "llama", "llama.context_length": "4096"}, None),
    ({"llama.context_length": 4096}, None),
    ({"general.architecture": "llama"}, None),
    (None, None),
])
def test_limit_is_read_from_the_model_details(monkeypatch, info, expected):
    session = MagicMock()
    session.__enter__.return_value.post.return_value = MagicMock(status_code=200, **{"json.return_value": {"model_info": info}})
    monkeypatch.setattr("core.ollama_http.OllamaSession", lambda: session)
    assert read_limit("http://127.0.0.1:11434", "m") == expected
