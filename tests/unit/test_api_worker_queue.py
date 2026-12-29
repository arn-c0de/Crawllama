"""Concurrency checks using real executor threads and isolated local stores."""
import asyncio
from concurrent.futures import ThreadPoolExecutor
from contextvars import ContextVar
from threading import Event
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from filelock import FileLock, Timeout

from api import runtime
from api.models import MemoryRequest, QueryRequest
from api.routers.memory import get_memory, memory_stats, recall, remember
from api.routers.query import query_endpoint
from api.sessions import PrincipalSessions
from api.worker_queue import run_serialized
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
