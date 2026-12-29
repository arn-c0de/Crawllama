"""Standard API queries snapshot cache status with the principal's session active."""

from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from api import runtime
from api.models import QueryRequest
from api.routers.query import query_endpoint


@pytest.mark.asyncio
@pytest.mark.parametrize("hit", [True, False])
async def test_cache_status_read_under_agent_lock(monkeypatch, hit):
    principal_session = object()
    original_session = object()

    class Agent:
        session = original_session

        def query(self, query, *, use_tools):
            assert query == "hello" and not use_tools
            self.hit = hit
            return "answer"

        @property
        def last_query_cached(self):
            assert runtime.agent_lock.locked()
            assert self.session is principal_session
            return self.hit

    agent = Agent()
    monkeypatch.setattr(runtime, "agent", agent)
    monkeypatch.setattr(runtime, "sessions", {"dev": principal_session})
    response = await query_endpoint(QueryRequest(query="hello", use_tools=False), "dev")

    assert response.answer == "answer"
    assert response.cached is hit
    assert agent.session is original_session


@pytest.mark.asyncio
async def test_agent_without_cache_status_defaults_to_miss(monkeypatch):
    agent = SimpleNamespace(query=Mock(return_value="answer"))
    monkeypatch.setattr(runtime, "agent", agent)
    monkeypatch.setattr(runtime, "sessions", None)

    response = await query_endpoint(QueryRequest(query="hello"), "dev")

    assert response.cached is False
    agent.query.assert_called_once_with("hello", use_tools=True)
