"""Watch which pages a query finds while it is still being answered.

The web chat installs a listener for one query; everything that receives search
results reports them here. What the search returns does not change.

Separate from :mod:`core.telemetry`, which must never carry search results.
"""
from __future__ import annotations

import contextvars
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from typing import Any

#: Called with the raw results of one search. They are not cleaned or unique.
Listener = Callable[[list[dict[str, Any]]], None]

_listener: contextvars.ContextVar[Listener | None] = contextvars.ContextVar("crawllama_live_sources", default=None)


@contextmanager
def listen(listener: Listener) -> Iterator[None]:
    token = _listener.set(listener)
    try:
        yield
    finally:
        _listener.reset(token)


def report(results: list[dict[str, Any]] | None) -> None:
    listener = _listener.get()
    if listener is not None and results:
        listener(results)
