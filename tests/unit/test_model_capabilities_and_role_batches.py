"""Claude model capabilities and batched role reads from Redis."""
from types import SimpleNamespace

import pytest

from core import rbac_manager
from core.cloud_llm_client import AnthropicClient
from core.model_registry import claude_accepts_sampling_params, get_model_context_window
from core.rbac_manager import RBACManager, Role

CURRENT_MODELS = [
    "claude-opus-5", "claude-opus-5-5", "claude-opus-5-6", "claude-sonnet-5", "claude-sonnet-5-6",
    "claude-haiku-5-5", "claude-fable-5-2", "claude-mythos-5-2", "claude-opus-4-8", "claude-opus-4-7",
]


@pytest.mark.parametrize("model", CURRENT_MODELS)
def test_current_claude_models_know_window_and_reject_sampling(model):
    assert get_model_context_window(model, "anthropic") == 1_000_000
    assert not claude_accepts_sampling_params(model)


@pytest.mark.parametrize("model", [
    "claude-opus-4-6", "claude-opus-4-20250514", "claude-sonnet-4-6", "claude-haiku-4-5", "claude-3-5-sonnet-20241022",
])
def test_older_claude_models_keep_sampling(model):
    assert claude_accepts_sampling_params(model)


def test_unknown_claude_model_gets_no_sampling_parameters():
    assert not claude_accepts_sampling_params("claude-opus-9")


@pytest.mark.parametrize(("model", "sent"), [("claude-opus-5-6", False), ("claude-sonnet-4-6", True)])
def test_anthropic_request_omits_rejected_temperature(model, sent):
    requests = []

    def create(**request):
        requests.append(request)
        return SimpleNamespace(content=[SimpleNamespace(type="text", text="ok")], usage=None, model=model)

    client = AnthropicClient.__new__(AnthropicClient)
    client.model, client.temperature, client.max_tokens, client.context_window = model, 0.7, 100, 100_000
    client.client = SimpleNamespace(messages=SimpleNamespace(create=create))

    assert client.generate("hi") == "ok"
    assert ("temperature" in requests[0]) is sent


def test_roles_are_read_in_batches(monkeypatch, fake_redis):
    monkeypatch.setattr(rbac_manager, "connect_redis", lambda *args, **kwargs: fake_redis)
    monkeypatch.setattr(rbac_manager, "_ROLE_BATCH_SIZE", 2)
    manager = RBACManager()
    assert manager.list_roles() == {}
    assert manager.get_stats()["redis_role_count"] == 0

    expected = {"a": Role.ADMIN, "b": Role.USER, "c": Role.USER, "d:x": Role.READ_ONLY, "e": Role.USER}
    for principal, role in expected.items():
        manager.assign_role(principal, role)

    batches = []
    mget = fake_redis.mget
    monkeypatch.setattr(fake_redis, "mget", lambda keys: batches.append(len(keys)) or mget(keys))
    monkeypatch.setattr(fake_redis, "get", lambda key: pytest.fail("read a single role"))

    assert manager.list_roles() == {principal: role.value for principal, role in expected.items()}
    assert batches == [2, 2, 1]
    stats = manager.get_stats()
    assert stats["redis_role_count"] == 5
    assert stats["role_distribution"] == {"admin": 1, "user": 3, "read_only": 1}
