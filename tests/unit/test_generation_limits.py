"""Model request budgets and scheduling without live providers or wall-clock waits."""
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from core.cloud_llm_client import AnthropicClient, GroqClient, OpenAIClient
from core.llm_client import _REQUEST_BURST, OllamaClient
from utils.tokens import CHARS_PER_TOKEN


@pytest.mark.parametrize("provider", [OpenAIClient, GroqClient, AnthropicClient])
@pytest.mark.parametrize("limit", [20, 70])
def test_cloud_message_budget_uses_request_limit(provider, limit):
    client = provider.__new__(provider)
    client.model = "test"
    client.context_window = 100
    client.max_tokens = 50
    client.temperature = 0.1
    client.client = Mock()
    if provider is AnthropicClient:
        create = client.client.messages.create
        create.return_value = SimpleNamespace(content=[])
    else:
        create = client.client.chat.completions.create
        create.return_value = SimpleNamespace(choices=[])

    original = "x" * 500 + "question"
    client.generate(original, system_prompt="rules", max_tokens=limit)
    request = create.call_args.kwargs
    prompt = request["messages"][-1]["content"]
    assert request["max_tokens"] == limit
    assert len(prompt) + len("rules") == (100 - limit) * CHARS_PER_TOKEN
    assert prompt.endswith("question")


@pytest.mark.parametrize("mode", ["standard", "collected"])
def test_local_budget_uses_effective_context_and_response_limits(mode):
    client = OllamaClient(num_ctx=200, max_tokens=50, max_requests_per_minute=0)
    client.session = Mock()
    response = client.session.post.return_value
    response.json.return_value = {"response": "ok"}
    response.iter_content.return_value = [b'{"response":"ok","done":true}\n']
    options = {"prompt": "x" * 600 + "question", "system_prompt": "rules", "max_tokens": 20, "num_ctx": 100}
    assert client.generate(stream=mode == "collected", **options) == "ok"

    body = client.session.post.call_args.kwargs["json"]
    assert len(body["prompt"]) + len(body["system"]) == 80 * CHARS_PER_TOKEN
    assert body["prompt"].endswith("question")


def test_parallel_requests_reserve_distinct_intervals(monkeypatch):
    client = OllamaClient(max_requests_per_minute=30)
    # Both waiting workers must reserve their slots before either wakes up.
    waiting = Barrier(2, timeout=3)
    delays = []

    def sleep(delay):
        delays.append(delay)
        waiting.wait()

    clock = SimpleNamespace(monotonic=lambda: 100.0, time=lambda: 100.0, sleep=sleep)
    monkeypatch.setattr("core.llm_client.time", clock)
    for _ in range(_REQUEST_BURST):  # one question's calls start back to back
        client._wait_for_rate_limit()
    assert delays == []
    with ThreadPoolExecutor(max_workers=2) as pool:
        futures = [pool.submit(client._wait_for_rate_limit) for _ in range(2)]
        for future in futures:
            future.result()
    assert sorted(delays) == [2.0, 4.0]


def test_reasoning_retry_refits_original_prompt_and_observes_rate_limit():
    client = OllamaClient(num_ctx=120, max_tokens=40)
    client.session = Mock()
    client._wait_for_rate_limit = Mock()
    client.session.post.return_value.json.side_effect = [
        {"response": "", "done_reason": "length", "thinking": "reasoning"},
        {"response": "ok"},
    ]
    assert client.generate("x" * 600 + "question", system_prompt="rules") == "ok"
    assert client._wait_for_rate_limit.call_count == 2
    first, retry = [call.kwargs["json"] for call in client.session.post.call_args_list]
    assert first["options"]["num_predict"] == 40
    assert retry["options"]["num_predict"] == 80
    assert len(first["prompt"]) + len("rules") == 80 * CHARS_PER_TOKEN
    assert len(retry["prompt"]) + len("rules") == 40 * CHARS_PER_TOKEN
    assert retry["prompt"].endswith("question")


@pytest.mark.parametrize(("provider", "key"), [("ollama", "num_ctx"), ("openai", "context_window")])
def test_factory_resolves_configured_window_and_direct_overrides(provider, key, monkeypatch):
    from core import cloud_llm_client

    factory = Mock()
    monkeypatch.setattr(cloud_llm_client, "get_llm_client", factory)
    config = {"provider": provider, "context_window": 32}
    cloud_llm_client.create_llm_client_from_config(config)
    assert factory.call_args.kwargs[key] == 32
    assert 0 < factory.call_args.kwargs["max_tokens"] < 32
    cloud_llm_client.create_llm_client_from_config(config, context_window=512, max_tokens=201)
    assert factory.call_args.kwargs[key] == 512
    assert factory.call_args.kwargs["max_tokens"] == 201


def test_reasoning_retry_also_covers_collected_streams():
    client = OllamaClient(num_ctx=400, max_tokens=40, max_requests_per_minute=0)
    client.session = Mock()
    client.session.post.return_value.iter_content.side_effect = [
        [b'{"response":"","thinking":"hmm"}\n{"response":"","done":true,"done_reason":"length"}\n'],
        [b'{"response":"o"}\n{"response":"k","done":true,"done_reason":"stop"}\n'],
    ]
    assert client.generate("question", stream=True) == "ok"
    budgets = [call.kwargs["json"]["options"]["num_predict"] for call in client.session.post.call_args_list]
    assert budgets == [40, 80]
