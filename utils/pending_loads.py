"""Coordinate cache misses without holding cache locks during construction."""
import threading
from collections.abc import Callable
from concurrent.futures import Future
from functools import partial
from typing import Any


class _Load(Future):
    def __init__(self):
        super().__init__()
        self.owner = threading.get_ident()


# Factories can depend on keys in other caches. Track only actual waits.
_waits: dict[int, _Load] = {}
_wait_lock = threading.Lock()


def _wait(key: str, load: _Load) -> Any:
    thread = threading.get_ident()
    with _wait_lock:
        current = load
        while not current.done():
            if current.owner == thread:
                raise RuntimeError(f"Circular dependency loading {key!r}")
            if current.owner not in _waits:
                break
            current = _waits[current.owner]
        _waits[thread] = load
    try:
        return load.result()
    finally:
        with _wait_lock:
            del _waits[thread]


class PendingLoads:
    """Reserve work under the cache lock, then run the returned callable outside it."""

    def __init__(self, lock):
        self._lock = lock
        self._pending: dict[str, _Load] = {}

    def reserve(self, key: str, create: Callable[[], Any], publish: Callable[[Any], None]) -> Callable:
        """Call while locked, immediately after a cache miss."""
        if key in self._pending:
            return partial(_wait, key, self._pending[key])
        load = self._pending[key] = _Load()

        def run():
            try:
                value = create()
                with self._lock:
                    if self._pending.get(key) is load:
                        publish(value)
                        del self._pending[key]
            except BaseException as exc:
                with self._lock:
                    if self._pending.get(key) is load:
                        del self._pending[key]
                load.set_exception(exc)
                raise
            load.set_result(value)
            return value

        return run

    def invalidate(self, key: str | None = None) -> None:
        """Detach pending writes while locked. Existing callers still get their result."""
        if key is None:
            self._pending.clear()
        else:
            self._pending.pop(key, None)
