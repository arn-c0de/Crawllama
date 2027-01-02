"""Runtime faults that the stricter type check (check_untyped_defs) pointed at."""
import asyncio
from types import SimpleNamespace

import pytest
from fastapi import HTTPException


class _FakeReply:
    def __init__(self, session, gate):
        self._session = session
        self._gate = gate
        self.status = 200
        self.charset = "utf-8"

    async def __aenter__(self):
        await self._gate.wait()
        if self._session.closed:
            raise RuntimeError("Session is closed")
        return self

    async def __aexit__(self, *exc):
        return False


class _FakeSession:
    """Stands in for aiohttp.ClientSession: a request on a closed session fails."""

    gates: dict[str, asyncio.Event] = {}
    started: list[str] = []

    def __init__(self, **_kwargs):
        self.closed = False

    def get(self, url, **_kwargs):
        ip = next(ip for ip in self.gates if ip in url)
        self.started.append(ip)
        return _FakeReply(self, self.gates[ip])

    async def close(self):
        self.closed = True

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        await self.close()


@pytest.mark.asyncio
async def test_overlapping_ip_lookups_on_one_instance_keep_their_own_session(monkeypatch):
    from core.osint import ip_intel

    first, second = "8.8.8.8", "1.1.1.1"
    _FakeSession.gates = {first: asyncio.Event(), second: asyncio.Event()}
    _FakeSession.started = []

    async def body(_response):
        return bytearray(b'{"country": "US"}')

    monkeypatch.setattr(ip_intel.aiohttp, "ClientSession", _FakeSession)
    monkeypatch.setattr(ip_intel.tor_mode, "aiohttp_connector", lambda: None)
    monkeypatch.setattr(ip_intel.tor_mode, "is_tor_enabled", lambda: False)
    monkeypatch.setattr(
        ip_intel.ProxyValidator, "load_from_env",
        classmethod(lambda cls: SimpleNamespace(is_configured=lambda: False)),
    )
    monkeypatch.setattr(ip_intel, "_read_provider_body", body)
    monkeypatch.setattr(ip_intel, "reverse_dns", lambda ip: None)

    intel = ip_intel.IPIntelligence()  # shared, as in OSINTTool
    services = len(intel.lookup_services)

    async def requests_started(ip):
        # The fake records each start in a plain list; wait_for bounds the wait.
        while _FakeSession.started.count(ip) < services:  # noqa: ASYNC110
            await asyncio.sleep(0)

    lookup_a = asyncio.create_task(intel.lookup_ip(first))
    await asyncio.wait_for(requests_started(first), 5)
    lookup_b = asyncio.create_task(intel.lookup_ip(second))
    await asyncio.wait_for(requests_started(second), 5)

    # The first lookup ends (and closes its session) while the second is still waiting.
    _FakeSession.gates[first].set()
    result_a = await asyncio.wait_for(lookup_a, 5)
    _FakeSession.gates[second].set()
    result_b = await asyncio.wait_for(lookup_b, 5)

    for result in (result_a, result_b):
        assert set(result["service_results"]) == set(intel.lookup_services)
        assert all(data == {"country": "US"} for data in result["service_results"].values())
    assert intel.session is None


@pytest.mark.asyncio
async def test_provider_response_without_session_names_the_cause(monkeypatch):
    from core.osint import ip_intel

    monkeypatch.setattr(ip_intel.tor_mode, "is_tor_enabled", lambda: False)
    monkeypatch.setattr(
        ip_intel.ProxyValidator, "load_from_env",
        classmethod(lambda cls: SimpleNamespace(is_configured=lambda: False)),
    )
    with pytest.raises(RuntimeError, match="open session"):
        await ip_intel.IPIntelligence()._provider_response("https://example.com/8.8.8.8")


@pytest.mark.asyncio
async def test_session_operation_after_agent_release_is_503(monkeypatch):
    from api import runtime
    from api.routers import session as session_router

    async def run_now(func, *args, principal_id=None, **kwargs):
        return func(*args, **kwargs)

    monkeypatch.setattr(runtime, "run_agent_operation", run_now)
    # Shutdown sets the agent to None; the endpoint checked it before the operation was queued.
    monkeypatch.setattr(runtime, "agent", None)

    with pytest.raises(HTTPException) as raised:
        await session_router._run_agent_session_op("save_session", "alice")
    assert raised.value.status_code == 503


def test_performance_timer_left_without_entering_says_so():
    from core.health.performance_tracker import PerformanceTimer, PerformanceTracker

    timer = PerformanceTimer(PerformanceTracker(), "op")
    with pytest.raises(RuntimeError, match="without being entered"):
        timer.__exit__(None, None, None)


def test_pinned_adapter_rejects_request_without_url():
    import requests

    from utils.safe_fetch import _PinnedIPAdapter

    adapter = _PinnedIPAdapter("example.com", "93.184.216.34")
    with pytest.raises(ValueError, match="differs from validated hostname"):
        adapter.send(requests.PreparedRequest())
