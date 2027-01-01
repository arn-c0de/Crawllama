"""Queue operations sharing a resource before assigning a worker thread."""
from __future__ import annotations

import asyncio
import threading
from collections import Counter
from collections.abc import Callable, Hashable
from typing import ParamSpec, TypeVar
from weakref import WeakValueDictionary

from fastapi import HTTPException, status

from utils.workers import drain_workers as drain_workers
from utils.workers import run_worker

P = ParamSpec("P")
T = TypeVar("T")

# Locks belong to one event loop. Weak values drop idle keys after the final
# worker and waiter release their references, including on loop shutdown.
_locks: WeakValueDictionary[tuple[asyncio.AbstractEventLoop, Hashable], asyncio.Lock] = WeakValueDictionary()
_registry_lock = threading.Lock()
_MAX_OPERATIONS = 128
_MAX_OPERATIONS_PER_RESOURCE = 32
_operations: Counter[asyncio.AbstractEventLoop] = Counter()
_resource_operations: Counter[tuple[asyncio.AbstractEventLoop, Hashable]] = Counter()


class WorkerQueueFull(HTTPException):
    """The API cannot admit more operations for a resource."""

    def __init__(self) -> None:
        super().__init__(status.HTTP_503_SERVICE_UNAVAILABLE, "The service is busy. Try again.",
                         headers={"Retry-After": "1"})


class _QueueAdmission:
    def __init__(self, keys: tuple[Hashable, ...]) -> None:
        self.loop = asyncio.get_running_loop()
        self.resources = tuple((self.loop, key) for key in keys)

    async def acquire(self) -> None:
        with _registry_lock:
            if _operations[self.loop] >= _MAX_OPERATIONS or any(
                _resource_operations[resource] >= _MAX_OPERATIONS_PER_RESOURCE for resource in self.resources
            ):
                raise WorkerQueueFull()
            _operations[self.loop] += 1
            _resource_operations.update(self.resources)

    def release(self) -> None:
        with _registry_lock:
            _operations[self.loop] -= 1
            if not _operations[self.loop]:
                del _operations[self.loop]
            for resource in self.resources:
                _resource_operations[resource] -= 1
                if not _resource_operations[resource]:
                    del _resource_operations[resource]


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
    keys = tuple(dict.fromkeys(keys))
    locks = tuple(_lock_for(key) for key in keys)
    return await run_worker((_QueueAdmission(keys), *locks), func, *args, **kwargs)
