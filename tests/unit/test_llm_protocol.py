"""Every LLM client must offer what the agents use: core.llm_protocol.LLMClient."""
import inspect
from types import SimpleNamespace
from typing import get_type_hints
from unittest.mock import Mock

import pytest

from core import cloud_llm_client
from core.cloud_llm_client import AnthropicClient, GroqClient, OpenAIClient
from core.llm_client import OllamaClient
from core.llm_protocol import LLMClient

CLIENTS = [OllamaClient, OpenAIClient, GroqClient, AnthropicClient]
METHODS = ["generate", "close"]
_BY_KEYWORD = (inspect.Parameter.POSITIONAL_OR_KEYWORD, inspect.Parameter.KEYWORD_ONLY)


def _build(cls, monkeypatch):
    """Construct a client without its SDK package or a running server."""
    if cls is OllamaClient:
        return cls(max_requests_per_minute=0)
    sdk = SimpleNamespace(**{cls.sdk_class: Mock(), "DefaultHttpxClient": Mock()})
    monkeypatch.setattr(cloud_llm_client.importlib, "import_module", lambda _name: sdk)
    monkeypatch.setattr("core.cloud_http.create_cloud_sdk", Mock())
    return cls(api_key="test-key", model="test-model")


@pytest.mark.parametrize("cls", CLIENTS)
def test_client_satisfies_the_protocol(cls, monkeypatch):
    client = _build(cls, monkeypatch)
    assert isinstance(client, LLMClient)
    assert isinstance(client.model, str) and client.model


def test_incomplete_client_is_rejected():
    assert not isinstance(SimpleNamespace(model="m", generate=lambda prompt: ""), LLMClient)


@pytest.mark.parametrize("method", METHODS)
@pytest.mark.parametrize("cls", CLIENTS)
def test_method_accepts_every_protocol_argument(cls, method):
    declared = inspect.signature(getattr(LLMClient, method))
    actual = inspect.signature(getattr(cls, method))
    declared_types = get_type_hints(getattr(LLMClient, method))
    actual_types = get_type_hints(getattr(cls, method))

    for name, parameter in declared.parameters.items():
        if name == "self":
            continue
        if parameter.kind is inspect.Parameter.VAR_KEYWORD:
            # Options such as stream or purpose must not raise a TypeError.
            assert any(p.kind is inspect.Parameter.VAR_KEYWORD for p in actual.parameters.values())
            continue
        found = actual.parameters[name]
        assert found.kind in _BY_KEYWORD
        assert found.default == parameter.default
        assert actual_types[name] == declared_types[name]
    assert actual_types["return"] == declared_types["return"]

    # A call with only the protocol's arguments must be complete.
    extra = [
        p.name for name, p in actual.parameters.items()
        if name not in declared.parameters and p.default is inspect.Parameter.empty
        and p.kind not in (inspect.Parameter.VAR_KEYWORD, inspect.Parameter.VAR_POSITIONAL)
    ]
    assert not extra


def test_factories_are_annotated_with_the_protocol():
    for factory in (cloud_llm_client.get_llm_client, cloud_llm_client.create_llm_client_from_config):
        assert get_type_hints(factory)["return"] is LLMClient
    assert get_type_hints(cloud_llm_client.BudgetedLLM)["client"] is LLMClient
