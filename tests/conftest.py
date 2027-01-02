"""Shared pytest fixtures and test isolation.

Historically ``tests/integration/test_api.py`` set ``CRAWLLAMA_DEV_MODE=true``
at import time, which leaked process-wide and silently disabled
authentication/CSRF/RBAC enforcement in the security test suite (so those
tests could not actually validate the protections). This autouse fixture makes
each test start with enforcement ON by default; suites that genuinely need the
development bypass (e.g. integration) re-enable it via their own conftest.
"""
import os
from unittest.mock import Mock

import pytest


def pytest_addoption(parser):
    parser.addoption(
        "--live-services", action="store_true",
        help="Use external services and Chroma's model in the web, domain and local index integration tests.",
    )


@pytest.fixture
def live_services(request):
    return request.config.getoption("--live-services")


@pytest.fixture(autouse=True)
def _default_dev_mode_off():
    """Run each test with auth/CSRF/RBAC enforcement ON by default."""
    prev = os.environ.get("CRAWLLAMA_DEV_MODE")
    os.environ["CRAWLLAMA_DEV_MODE"] = "false"
    try:
        yield
    finally:
        if prev is None:
            os.environ.pop("CRAWLLAMA_DEV_MODE", None)
        else:
            os.environ["CRAWLLAMA_DEV_MODE"] = prev


@pytest.fixture(autouse=True)
def _no_ollama_lookup(monkeypatch):
    """Token budgets must not depend on the models installed on the test machine."""
    from core import ollama_limits

    monkeypatch.setattr(ollama_limits, "_read_limit", lambda base_url, model: None)
    monkeypatch.setattr(ollama_limits, "_known", {})
    monkeypatch.setattr(ollama_limits, "_failed", {})


@pytest.fixture
def fake_redis_server():
    """A distinct in-memory database for each test, even with a fixed host."""
    import fakeredis

    return fakeredis.FakeServer()


@pytest.fixture
def fake_redis(fake_redis_server):
    """Keep redis-py's peer-address lookup local during fake connections."""
    import fakeredis

    client = fakeredis.FakeStrictRedis(
        host="127.0.0.1", server=fake_redis_server, decode_responses=True
    )
    try:
        yield client
    finally:
        client.close()


@pytest.fixture
def make_agent(tmp_path, monkeypatch):
    """Build isolated agents without a live model or global runtime activation."""
    from core.agent import SearchAgent
    from core.agent_runtime import release_agents

    agents = []
    monkeypatch.setattr("core.agent.agent.health_checker.is_healthy", lambda _: True)

    def build(*, llm=None, cache=None, history_chars=500, provider="ollama", model="qwen3:8b"):
        client = llm if llm is not None else Mock()
        config = {
            "paths": {"session_file": str(tmp_path / "session.json")},
            "cache": {"enabled": False},
            "rag": {"enabled": False},
            "context_limits": {"small": history_chars},
            "llm": {"provider": provider, "model": model},
        }
        with monkeypatch.context() as scoped:
            scoped.setattr("core.cloud_llm_client.get_llm_client", Mock(return_value=client))
            agent = SearchAgent(config, defer_activation=True)
        agents.append(agent)
        agent.cache = cache
        return agent

    yield build
    for agent in agents:
        release_agents(agent)
