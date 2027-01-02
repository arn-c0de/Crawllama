"""The context window never exceeds what the Ollama model supports."""
from unittest.mock import Mock

import pytest

from core import cloud_llm_client
from core.ollama_http import reply_context_limit
from core.prompt_budget import compute_token_budgets


@pytest.mark.parametrize("info,expected", [
    ({"model_info": {"general.architecture": "llama", "llama.context_length": 4096}}, 4096),
    ({"model_info": {"general.architecture": "llama", "llama.context_length": "4096"}}, None),
    ({"model_info": {"llama.context_length": 4096}}, None),
    ({}, None),
])
def test_limit_is_read_from_the_model_description(info, expected):
    assert reply_context_limit(info) == expected


@pytest.mark.parametrize("configured,limit,window", [(32768, 4096, 4096), (8192, 32768, 8192), (32768, None, 32768)])
def test_configured_window_is_reduced_to_the_limit(configured, limit, window):
    config = {"context_window": configured, "max_tokens": 18000}
    result, max_tokens, reserve = compute_token_budgets(config, "ollama", "wizardlm-uncensored:13b", limit)
    assert result == window
    assert max_tokens <= window - 512
    assert reserve < window


def test_only_ollama_models_are_looked_up(monkeypatch):
    probe, factory = Mock(return_value=4096), Mock()
    monkeypatch.setattr(cloud_llm_client, "model_context_limit", probe)
    monkeypatch.setattr(cloud_llm_client, "get_llm_client", factory)
    llm = {"model": "small:1b", "context_window": 32768}
    assert cloud_llm_client.create_budgeted_llm_client({**llm, "provider": "ollama"}).context_window == 4096
    assert factory.call_args.kwargs["num_ctx"] == 4096
    assert cloud_llm_client.create_budgeted_llm_client({**llm, "provider": "openai"}).context_window == 32768
    probe.assert_called_once()
