"""Concurrency checks using real executor threads and isolated local stores."""
import asyncio
from concurrent.futures import ThreadPoolExecutor
from contextvars import ContextVar
from threading import Event
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from filelock import FileLock, Timeout

from api import runtime, worker_queue
from api.models import MemoryRequest, QueryRequest
from api.routers.memory import get_memory, memory_stats, recall, remember
from api.routers.query import query_endpoint
from api.sessions import PrincipalSessions
from api.worker_queue import WorkerQueueFull, run_serialized
from core.memory_store import MemoryStore


@pytest.fixture
def stores(tmp_path, monkeypatch):
    sessions = PrincipalSessions(tmp_path / "sessions")
    monkeypatch.setattr(runtime, "sessions", sessions)
    monkeypatch.setattr(runtime, "memory_store", MemoryStore(str(tmp_path / "memory.json")))
    monkeypatch.setattr(runtime, "agent", SimpleNamespace(session=None))
    return sessions


def test_same_user_waiters_leave_workers_for_other_users(stores, monkeypatch):
    release = Event()

    async def run():
        loop = asyncio.get_running_loop()
        loop.set_default_executor(ThreadPoolExecutor(max_workers=2))
        started = asyncio.Event()

        def graph(*args, **kwargs):
            loop.call_soon_threadsafe(started.set)
            assert release.wait(5)
            return {"answer": "completed"}

        monkeypatch.setattr(runtime, "multihop_agent", SimpleNamespace(query=graph))
        first = asyncio.create_task(query_endpoint(QueryRequest(query="topic", use_multihop=True), "alice"))
        await asyncio.wait_for(started.wait(), 2)
        waiting = [asyncio.create_task(memory_stats("alice")) for _ in range(8)]
        try:
            await asyncio.sleep(0)
            response = await asyncio.wait_for(memory_stats("bob"), 2)
            assert response["summary"]["total_entries"] == 0
            assert not any(task.done() for task in waiting)
        finally:
            release.set()
            await asyncio.gather(first, *waiting)
        assert stores.get("alice").last_full_response == "completed"

    asyncio.run(run())


@pytest.mark.asyncio
async def test_cancellation_keeps_running_worker_in_order_and_skips_waiter():
    loop = asyncio.get_running_loop()
    started = asyncio.Event()
    release = Event()
    calls = []

    def first():
        loop.call_soon_threadsafe(started.set)
        assert release.wait(5)
        calls.append("finished")
        raise RuntimeError("late worker failure")

    running = asyncio.create_task(run_serialized("same", first))
    await asyncio.wait_for(started.wait(), 2)
    try:
        running.cancel()
        with pytest.raises(asyncio.CancelledError):
            await running
        waiter = asyncio.create_task(run_serialized("same", calls.append, "cancelled"))
        following = asyncio.create_task(run_serialized("same", calls.append, "next"))
        await asyncio.sleep(0)
        waiter.cancel()
        with pytest.raises(asyncio.CancelledError):
            await waiter
        await run_serialized("different", calls.append, "other")
        assert calls == ["other"]
    finally:
        release.set()
    await asyncio.wait_for(following, 2)
    assert calls == ["other", "finished", "next"]


@pytest.mark.asyncio
async def test_queue_rejects_excess_waiters_and_recovers_after_cancellation(monkeypatch):
    monkeypatch.setattr(worker_queue, "_MAX_OPERATIONS_PER_RESOURCE", 2)
    monkeypatch.setattr(worker_queue, "_MAX_OPERATIONS", 3)
    loop = asyncio.get_running_loop()
    entered, release = asyncio.Event(), Event()
    called = Mock()

    def hold():
        loop.call_soon_threadsafe(entered.set)
        assert release.wait(5)

    first = asyncio.create_task(run_serialized("agent", hold))
    await asyncio.wait_for(entered.wait(), 2)
    waiting = asyncio.create_task(run_serialized("agent", called))
    try:
        await asyncio.sleep(0)
        first.cancel()
        with pytest.raises(asyncio.CancelledError):
            await first
        with pytest.raises(WorkerQueueFull) as error:
            await run_serialized("agent", called)
        assert error.value.headers["Retry-After"] == "1"
        with monkeypatch.context() as busy:
            busy.setattr(worker_queue, "_MAX_OPERATIONS", 2)
            with pytest.raises(WorkerQueueFull):
                await run_serialized("memory", called)
        await run_serialized("memory", lambda: None)
        waiting.cancel()
        with pytest.raises(asyncio.CancelledError):
            await waiting
        replacement = asyncio.create_task(run_serialized("agent", lambda: "finished"))
    finally:
        release.set()
    assert await asyncio.wait_for(replacement, 2) == "finished"
    called.assert_not_called()


@pytest.mark.asyncio
async def test_agent_admission_keeps_capacity_for_other_principals(stores, monkeypatch):
    monkeypatch.setattr(runtime, "_MAX_PRINCIPAL_OPERATIONS", 1)
    monkeypatch.setattr(runtime, "_MAX_DIAGNOSTIC_OPERATIONS", 1)
    monkeypatch.setattr(worker_queue, "_MAX_OPERATIONS_PER_RESOURCE", 3)
    loop = asyncio.get_running_loop()
    entered, release = asyncio.Event(), Event()

    def hold():
        loop.call_soon_threadsafe(entered.set)
        assert release.wait(5)

    first = asyncio.create_task(runtime.run_agent_operation(hold, principal_id="alice"))
    await asyncio.wait_for(entered.wait(), 2)
    pending = [first]
    try:
        with pytest.raises(WorkerQueueFull):
            await runtime.run_agent_operation(lambda: None, principal_id="alice")
        diagnostic = asyncio.create_task(runtime.run_agent_diagnostic(lambda: "stats"))
        pending.append(diagnostic)
        await asyncio.sleep(0)
        with pytest.raises(WorkerQueueFull):
            await runtime.run_agent_diagnostic(lambda: None)
        other = asyncio.create_task(runtime.run_agent_operation(lambda: "answer", principal_id="bob"))
        pending.append(other)
        await asyncio.sleep(0)
        assert not other.done()
    finally:
        release.set()
        await asyncio.gather(*pending)
    assert diagnostic.result() == "stats"
    assert other.result() == "answer"
    assert await runtime.run_agent_operation(lambda: "ready", principal_id="alice") == "ready"


def test_cancellation_before_thread_assignment_skips_mutation():
    mutation = Mock()

    async def run():
        loop = asyncio.get_running_loop()
        pool = ThreadPoolExecutor(max_workers=1)
        loop.set_default_executor(pool)
        release = Event()
        busy = loop.run_in_executor(None, release.wait, 5)
        try:
            pending = asyncio.create_task(run_serialized("alice", mutation))
            await asyncio.sleep(0)
            await asyncio.sleep(0)
            pending.cancel()
            with pytest.raises(asyncio.CancelledError):
                await pending
        finally:
            release.set()
            await busy
        await asyncio.wait_for(run_serialized("alice", lambda: None), 2)

    asyncio.run(run())
    mutation.assert_not_called()


@pytest.mark.asyncio
async def test_worker_context_and_exception_propagation():
    request = ContextVar("request", default="none")
    request.set("test")
    with pytest.raises(ValueError, match="bad argument"):
        await run_serialized("key", Mock(side_effect=ValueError("bad argument")))
    assert await run_serialized("key", request.get) == "test"


@pytest.mark.asyncio
async def test_memory_response_is_a_snapshot(stores):
    await remember(MemoryRequest(category="note", value="first"), "dev")
    previous = await get_memory("dev")
    notes = await recall("notes", "dev")
    await remember(MemoryRequest(category="note", value="second"), "dev")
    assert len(previous["data"]["notes"]) == notes["count"] == len(notes["results"]) == 1
    assert (await recall("notes", "dev"))["count"] == 2


def test_bootstrap_memory_has_a_cross_process_lock(stores):
    other = FileLock(stores.base_dir / "legacy.lock", timeout=0)
    with runtime.principal_memory("dev"):
        with pytest.raises(Timeout):
            other.acquire()
    with other:
        assert other.is_locked


def test_agent_waiters_leave_threads_for_independent_memory_requests(stores):
    async def run():
        loop = asyncio.get_running_loop()
        loop.set_default_executor(ThreadPoolExecutor(max_workers=2))
        started = asyncio.Event()
        release = Event()
        mutation = Mock()

        def slow_query():
            loop.call_soon_threadsafe(started.set)
            assert release.wait(5)

        first = asyncio.create_task(runtime.run_agent_operation(slow_query, principal_id="alice"))
        await asyncio.wait_for(started.wait(), 2)
        waiting = asyncio.create_task(runtime.run_agent_operation(mutation, principal_id="bob"))
        try:
            # Let the second request enter the agent queue.
            await asyncio.sleep(0)
            await asyncio.sleep(0)
            stats = await asyncio.wait_for(memory_stats("carol"), 1)
            assert stats["summary"]["total_entries"] == 0
            waiting.cancel()
            with pytest.raises(asyncio.CancelledError):
                await waiting
            # Cancellation must release Bob's memory queue while Alice is still running.
            await asyncio.wait_for(memory_stats("bob"), 1)
        finally:
            release.set()
            await asyncio.gather(first, waiting, return_exceptions=True)
        await runtime.run_agent_operation(lambda: None, principal_id="bob")
        mutation.assert_not_called()

    asyncio.run(run())


@pytest.mark.asyncio
async def test_stats_run_off_loop_and_do_not_need_a_session(stores, monkeypatch):
    from threading import get_ident

    from api.routers.system import stats_endpoint

    loop_thread = get_ident()

    def stats():
        assert get_ident() != loop_thread
        assert runtime.agent_lock.locked()
        return {"tools_available": 3}

    monkeypatch.setattr(runtime.agent, "get_stats", stats, raising=False)
    monkeypatch.setattr(runtime, "system_monitor", None)
    monkeypatch.setattr(runtime, "performance_tracker", None)
    request = SimpleNamespace(app=SimpleNamespace(state=SimpleNamespace()))
    result = await stats_endpoint(request)
    assert result.agent_stats == {"tools_available": 3}
    assert result.uptime == 0
    assert runtime.agent.session is None


@pytest.mark.asyncio
async def test_config_read_does_not_wait_on_a_thread_lock_in_the_loop(monkeypatch):
    from threading import get_ident

    from api.routers import config

    loop_thread = get_ident()

    def filter_config(values):
        assert get_ident() != loop_thread
        return {"filtered": True}

    monkeypatch.setattr(config, "filter_sensitive_config", filter_config)
    assert (await config.get_config())["data"] == {"filtered": True}


@pytest.mark.asyncio
async def test_shutdown_waits_for_detached_worker(monkeypatch):
    from api import startup

    entered, release = Event(), Event()
    order = []

    def write():
        entered.set()
        assert release.wait(5)
        order.append("write")

    monkeypatch.setattr(runtime, "redis_rate_limiter", None)
    monkeypatch.setattr(runtime, "system_monitor", None)
    monkeypatch.setattr(startup, "shutdown_monitoring", lambda: order.append("monitor"))
    monkeypatch.setattr(startup, "shutdown_plugins", lambda *_: order.append("plugins"))
    request = asyncio.create_task(run_serialized("write", write))
    try:
        assert await asyncio.to_thread(entered.wait, 2)
        request.cancel()
        with pytest.raises(asyncio.CancelledError):
            await request
        closing = asyncio.create_task(startup.shutdown())
        await asyncio.sleep(0)
        assert not closing.done()
    finally:
        release.set()
    await asyncio.wait_for(closing, 3)
    assert order == ["write", "monitor", "plugins"]


@pytest.mark.asyncio
async def test_shutdown_isolates_failures_and_runs_off_loop(monkeypatch, caplog):
    from threading import get_ident

    from api import startup

    loop_thread = get_ident()
    calls = []

    def fail(stage):
        calls.append((stage, get_ident()))
        raise RuntimeError("private connection details")

    monkeypatch.setattr(runtime, "redis_rate_limiter", SimpleNamespace(close=lambda: fail("redis")))
    monkeypatch.setattr(runtime, "system_monitor", object())
    monkeypatch.setattr(runtime, "performance_tracker", object())
    monkeypatch.setattr(startup, "print_health_summary", lambda: fail("summary"))
    monkeypatch.setattr(startup, "shutdown_monitoring", lambda: fail("monitor"))
    monkeypatch.setattr(startup, "shutdown_plugins", lambda *_: calls.append(("plugins", get_ident())))
    await startup.shutdown()
    assert [stage for stage, _ in calls] == ["redis", "summary", "monitor", "plugins"]
    assert all(thread != loop_thread for _, thread in calls)
    assert "private connection details" not in caplog.text


@pytest.mark.asyncio
async def test_lifespan_cleans_up_on_error(monkeypatch):
    from unittest.mock import AsyncMock

    import app

    cleanup = AsyncMock()
    monkeypatch.setattr(app, "startup", AsyncMock())
    monkeypatch.setattr(app, "shutdown", cleanup)
    with pytest.raises(RuntimeError, match="lifespan failure"):
        async with app.lifespan(app.app):
            raise RuntimeError("lifespan failure")
    cleanup.assert_awaited_once()


@pytest.mark.asyncio
async def test_request_durations_and_cancellation_audit(monkeypatch):
    from api import middleware

    request = SimpleNamespace(
        url=SimpleNamespace(path="/query"), method="POST", headers={}, cookies={},
        scope={"route": SimpleNamespace(path="/query")},
    )
    audit = Mock()
    clock = Mock()
    clock.monotonic.side_effect = [10.0, 10.25, 30.0, 30.5]
    monkeypatch.setattr(middleware, "time", clock)
    monkeypatch.setattr(middleware, "audit_logger", audit)
    monkeypatch.setattr(middleware, "client_ip", lambda _: "127.0.0.1")

    async def cancel(_):
        raise asyncio.CancelledError

    with pytest.raises(asyncio.CancelledError):
        await middleware.audit_logging_middleware(request, cancel)
    fields = audit.log_api_request.call_args.kwargs
    assert fields["error"] == "CancelledError"
    assert fields["response_time"] == 0.25

    async def respond(_):
        return SimpleNamespace(status_code=200, headers={})

    response = await middleware.log_requests(request, respond)
    assert response.headers["X-Process-Time"] == "0.5"
