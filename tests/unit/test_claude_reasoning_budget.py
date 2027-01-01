"""Claude models that reason by default need room for it in max_tokens."""
from types import SimpleNamespace

import pytest

from core.cloud_llm_client import AnthropicClient
from core.model_registry import claude_thinks_by_default


def _reply(text, stop_reason="end_turn"):
    blocks = [SimpleNamespace(type="thinking", thinking="")]
    if text:
        blocks.append(SimpleNamespace(type="text", text=text))
    return SimpleNamespace(content=blocks, stop_reason=stop_reason, usage=None, model="m")


def _client(model, *replies, max_tokens=4096):
    requests, pending = [], iter(replies)
    client = AnthropicClient.__new__(AnthropicClient)
    client.model, client.temperature, client.max_tokens, client.context_window = model, 0.7, max_tokens, 100_000
    client.client = SimpleNamespace(messages=SimpleNamespace(
        create=lambda **request: requests.append(request) or next(pending)
    ))
    return client, requests


@pytest.mark.parametrize(("model", "thinks"), [
    ("claude-opus-5-6", True), ("claude-sonnet-5", True), ("claude-haiku-5-5", True), ("claude-fable-5-2", True),
    ("claude-opus-4-8", False), ("claude-opus-4-7", False), ("claude-sonnet-4-6", False), ("claude-haiku-4-5", False),
])
def test_models_that_reason_by_default(model, thinks):
    assert claude_thinks_by_default(model) is thinks


def test_decision_gets_full_budget_and_low_effort():
    client, requests = _client("claude-opus-5-6", _reply("YES"))
    assert client.generate("route?", purpose="decision", max_tokens=12) == "YES"
    assert requests[0]["max_tokens"] == 4096
    assert requests[0]["output_config"] == {"effort": "low"}
    assert "purpose" not in requests[0]


def test_decision_keeps_its_cap_on_models_without_default_reasoning():
    client, requests = _client("claude-opus-4-8", _reply("YES"))
    client.generate("route?", purpose="decision", max_tokens=12)
    assert requests[0]["max_tokens"] == 12
    assert "output_config" not in requests[0]


def test_answer_is_retried_once_when_reasoning_used_the_budget():
    client, requests = _client("claude-opus-5-6", _reply("", "max_tokens"), _reply("answer"))
    assert client.generate("question", system_prompt="rules", max_tokens=600) == "answer"
    assert [request["max_tokens"] for request in requests] == [600, 1200]
    assert requests[1]["system"] == "rules"

    client, requests = _client("claude-opus-5-6", _reply("", "max_tokens"), _reply("", "max_tokens"))
    assert client.generate("question") == ""
    assert len(requests) == 2


@pytest.mark.parametrize("reply", [_reply("partial", "max_tokens"), _reply("", "refusal"), _reply("")])
def test_other_replies_are_not_retried(reply):
    client, requests = _client("claude-opus-5-6", reply)
    client.generate("question")
    assert len(requests) == 1
