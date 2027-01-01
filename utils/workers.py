"""Cancellation-safe offloading and bounded async iteration."""
from __future__ import annotations

import asyncio
import threading
from collections.abc import Awaitable, Callable, Sequence
from contextlib import ExitStack
from typing import ParamSpec, Protocol, TypeVar, cast
from weakref import WeakValueDictionary

P = ParamSpec("P")
T = TypeVar("T")
R = TypeVar("R")

_registry_lock = threading.Lock()
_active_workers: set[asyncio.Task] = set()


class WorkerSlot(Protocol):
    async def acquire(self) -> object: ...

    def release(self) -> None: ...


async def drain_workers() -> None:
    """Wait for dispatched work in the current event loop."""
    loop = asyncio.get_running_loop()
    with _registry_lock:
        pending = [task for task in _active_workers if task.get_loop() is loop]
    await asyncio.gather(*(asyncio.shield(task) for task in pending), return_exceptions=True)


class WorkerLimit:
    """One capacity limit per event loop, shared across calls on the same instance."""

    def __init__(self, capacity: int):
        if capacity < 1:
            raise ValueError("max_concurrent must be positive")
        self.capacity = capacity
        self._limits: WeakValueDictionary[asyncio.AbstractEventLoop, asyncio.Semaphore] = WeakValueDictionary()

    def semaphore(self) -> asyncio.Semaphore:
        loop = asyncio.get_running_loop()
        with _registry_lock:
            limit = self._limits.get(loop)
            if limit is None:
                limit = self._limits[loop] = asyncio.Semaphore(self.capacity)
            return limit

    async def run(self, func: Callable[P, T], /, *args: P.args, **kwargs: P.kwargs) -> T:
        return await run_worker((self.semaphore(),), func, *args, **kwargs)


async def run_worker(
    locks: Sequence[WorkerSlot],
    func: Callable[P, T], /, *args: P.args, **kwargs: P.kwargs,
) -> T:
    """Transfer acquired slots to the thread until completion, even on cancellation."""
    cancelled = threading.Event()

    def invoke() -> T:
        # A cancelled request still waiting for a free executor thread must
        # not start a mutation (e.g. clear_session) after the caller has left.
        if cancelled.is_set():
            raise asyncio.CancelledError
        return func(*args, **kwargs)

    with ExitStack() as waiting:
        for lock in locks:
            await lock.acquire()
            waiting.callback(lock.release)
        worker = asyncio.create_task(asyncio.to_thread(invoke))
        held = waiting.pop_all()

    def finished(task: asyncio.Task[T]) -> None:
        with _registry_lock:
            _active_workers.discard(task)
        held.close()
        if not task.cancelled():
            task.exception()  # Observe late errors even if the request was cancelled.

    with _registry_lock:
        _active_workers.add(worker)
    worker.add_done_callback(finished)
    try:
        return await asyncio.shield(worker)
    except asyncio.CancelledError:
        cancelled.set()
        raise


async def bounded_map(
    items: Sequence[T], operation: Callable[[T], Awaitable[R]], limit: int,
) -> list[R]:
    """Preserve input order with at most limit tasks and stop dispatch on failure."""
    if limit < 1:
        raise ValueError("limit must be positive")
    remaining = iter(enumerate(items))
    results: list[R | None] = [None] * len(items)

    async def consume() -> None:
        # Iteration is synchronous and shared only by tasks on this loop.
        for index, item in remaining:
            results[index] = await operation(item)

    workers = [asyncio.create_task(consume()) for _ in range(min(limit, len(items)))]
    try:
        await asyncio.gather(*workers)
    except BaseException:
        for worker in workers:
            worker.cancel()
        await asyncio.gather(*workers, return_exceptions=True)
        raise
    return cast(list[R], results)
