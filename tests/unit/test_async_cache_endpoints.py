"""The cache endpoints run filesystem operations outside the API event loop."""
from threading import get_ident
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from fastapi import HTTPException

from api import runtime
from api.routers.session import cache_stats, clear_cache

pytestmark = pytest.mark.asyncio


@pytest.mark.parametrize(("endpoint", "method", "value", "expected"), [
    (clear_cache, "clear", 3, {"status": "success", "message": "Cache cleared (3 entries)"}),
    (cache_stats, "get_stats", {"size": 2}, {"status": "success", "data": {"size": 2}}),
])
async def test_cache_access_runs_in_worker_with_agent_lock(monkeypatch, endpoint, method, value, expected):
    loop_thread = get_ident()

    def operation():
        assert get_ident() != loop_thread
        assert runtime.agent_lock.locked()
        return value

    cache = SimpleNamespace(**{method: operation})
    monkeypatch.setattr(runtime, "agent", SimpleNamespace(cache=cache))
    assert await endpoint() == expected


@pytest.mark.parametrize("agent", [None, SimpleNamespace(cache=None)])
async def test_missing_cache_is_informational(monkeypatch, agent):
    monkeypatch.setattr(runtime, "agent", agent)
    assert await clear_cache() == {"status": "info", "message": "No cache to clear"}
    assert await cache_stats() == {"status": "info", "message": "No cache available", "data": {}}


@pytest.mark.parametrize(("endpoint", "method", "detail"), [
    (clear_cache, "clear", "Failed to clear cache"),
    (cache_stats, "get_stats", "Failed to get cache stats"),
])
async def test_worker_failure_keeps_generic_http_error(monkeypatch, endpoint, method, detail):
    cache = SimpleNamespace(**{method: Mock(side_effect=OSError("private file path"))})
    monkeypatch.setattr(runtime, "agent", SimpleNamespace(cache=cache))
    with pytest.raises(HTTPException) as error:
        await endpoint()
    assert error.value.status_code == 500
    assert error.value.detail == detail
