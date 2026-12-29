"""Queue operations sharing a resource before assigning a worker thread."""
from __future__ import annotations

import asyncio
import threading
from collections.abc import Callable, Hashable
from typing import ParamSpec, TypeVar
from weakref import WeakValueDictionary

from utils.workers import drain_workers as drain_workers
from utils.workers import run_worker

P = ParamSpec("P")
T = TypeVar("T")

# Locks belong to one event loop. Weak values drop idle keys after the final
# worker and waiter release their references, including on loop shutdown.
_locks: WeakValueDictionary[tuple[asyncio.AbstractEventLoop, Hashable], asyncio.Lock] = WeakValueDictionary()
_registry_lock = threading.Lock()


def _lock_for(key: Hashable) -> asyncio.Lock:
    identity = (asyncio.get_running_loop(), key)
    with _registry_lock:
        lock = _locks.get(identity)
        if lock is None:
            lock = _locks[identity] = asyncio.Lock()
        return lock


async def run_serialized(key: Hashable, func: Callable[P, T], /, *args: P.args, **kwargs: P.kwargs) -> T:
    """Offload one operation per key at a time, retaining the caller's context."""
    return await run_serialized_many((key,), func, *args, **kwargs)


async def run_serialized_many(
    keys: tuple[Hashable, ...], func: Callable[P, T], /, *args: P.args, **kwargs: P.kwargs
) -> T:
    """Queue for all resources before taking an executor thread.

    Callers acquire resources in the same order (principal before agent).
    Once dispatched, a worker owns the locks until its synchronous call ends,
    even if the request awaiting it is cancelled.
    """
    locks = tuple(_lock_for(key) for key in dict.fromkeys(keys))
    return await run_worker(locks, func, *args, **kwargs)
