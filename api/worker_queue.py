"""Queue operations sharing a resource before assigning a worker thread."""
from __future__ import annotations

import asyncio
import threading
from collections.abc import Callable, Hashable
from typing import ParamSpec, TypeVar
from weakref import WeakValueDictionary

P = ParamSpec("P")
T = TypeVar("T")

# Locks belong to one event loop. Weak values drop idle keys after the final
# worker and waiter release their references, including on loop shutdown.
_locks: WeakValueDictionary[tuple[asyncio.AbstractEventLoop, Hashable], asyncio.Lock] = WeakValueDictionary()
_registry_lock = threading.Lock()


async def run_serialized(key: Hashable, func: Callable[P, T], /, *args: P.args, **kwargs: P.kwargs) -> T:
    """Offload one operation per key at a time, retaining the caller's context.

    The synchronous operation may outlive its request. Keep its place in line
    until it actually finishes so the next request cannot overtake it.
    """
    identity = (asyncio.get_running_loop(), key)
    with _registry_lock:
        lock = _locks.get(identity)
        if lock is None:
            lock = _locks[identity] = asyncio.Lock()

    cancelled = threading.Event()

    def invoke() -> T:
        # A cancelled request still waiting for a free executor thread must
        # not start a mutation (e.g. clear_session) after the caller has left.
        if cancelled.is_set():
            raise asyncio.CancelledError
        return func(*args, **kwargs)

    await lock.acquire()
    try:
        worker = asyncio.create_task(asyncio.to_thread(invoke))
    except BaseException:
        lock.release()
        raise

    def finished(task: asyncio.Task[T]) -> None:
        lock.release()
        if not task.cancelled():
            task.exception()  # Observe late errors even if the request was cancelled.

    worker.add_done_callback(finished)
    try:
        return await asyncio.shield(worker)
    except asyncio.CancelledError:
        cancelled.set()
        raise
