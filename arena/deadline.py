"""Time limit for one scenario (``timeout_s``).

On POSIX systems a timer signal interrupts the main thread. Elsewhere (Windows,
worker threads) a running scenario cannot be interrupted safely; the runner then
fails it once it returns. Threads started by the scenario are not killed.
"""

from __future__ import annotations

import contextlib
import signal
import threading
import time
from collections.abc import Iterator


class ScenarioTimeout(BaseException):
    """Raised in the running scenario; no ``Exception``, so agent code cannot swallow it."""


@contextlib.contextmanager
def deadline(seconds: float) -> Iterator[None]:
    """Raise :class:`ScenarioTimeout` in the block after *seconds* (<= 0: no limit)."""
    if seconds <= 0 or not hasattr(signal, "setitimer") or threading.current_thread() is not threading.main_thread():
        yield
        return

    def expire(_signum, _frame):
        raise ScenarioTimeout

    started = time.monotonic()
    previous_handler = signal.signal(signal.SIGALRM, expire)
    previous_delay, previous_interval = signal.setitimer(signal.ITIMER_REAL, seconds)
    try:
        yield
    finally:
        signal.setitimer(signal.ITIMER_REAL, 0)
        signal.signal(signal.SIGALRM, previous_handler)
        if previous_delay:  # an outer timer keeps its own due time
            remaining = max(0.001, previous_delay - (time.monotonic() - started))
            signal.setitimer(signal.ITIMER_REAL, remaining, previous_interval)
