"""Client selection at startup without contacting a model provider."""
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from cli.providers import PROVIDERS
from core import cloud_llm_client as clients
from core.bootstrap import build_adaptive_system


@pytest.mark.parametrize("provider", list(PROVIDERS))
def test_client_and_budget_follow_cli_model_defaults(monkeypatch, provider):
    factory = Mock()
    monkeypatch.setattr(clients, "get_llm_client", factory)
    config = {"provider": provider.upper()}
    expected = PROVIDERS[provider].default_model
    clients.create_llm_client_from_config(config)
    factory.assert_called_once()
    assert factory.call_args.args == (provider,)
    assert factory.call_args.kwargs["model"] == expected
    budget = clients.create_budgeted_llm_client(config)
    assert budget.model_name == factory.call_args.kwargs["model"] == expected
    clients.create_llm_client_from_config({**config, "model": "configured"}, model="override")
    assert factory.call_args.kwargs["model"] == "override"


@pytest.mark.parametrize("same_config", [True, False])
def test_classifier_shares_search_client_only_for_same_config(monkeypatch, same_config):
    factory = Mock()
    initialize = Mock()
    monkeypatch.setattr(clients, "create_llm_client_from_config", factory)
    monkeypatch.setattr("core.adaptive_integration.initialize_adaptive_system", initialize)
    config = {"llm": {"provider": "groq"}}
    agent = SimpleNamespace(config=config if same_config else {}, llm=Mock())
    build_adaptive_system(config, agent, Mock())
    if same_config:
        factory.assert_not_called()
        assert initialize.call_args.kwargs["llm"] is agent.llm
    else:
        factory.assert_called_once_with(config["llm"])
        assert initialize.call_args.kwargs["llm"] is factory.return_value
