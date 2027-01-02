"""Watch an answer while the model writes it.

The web chat installs a listener for one query. Model clients that can stream
then report their output to it. What they return does not change, so the
hallucination check, retries and escalation still see only complete answers.

Separate from :mod:`core.telemetry`, which must never carry model output.
"""
from __future__ import annotations

import contextvars
from collections.abc import Callable, Iterator
from contextlib import contextmanager

#: Called with an event and its text:
#: ``start``    a new answer begins and replaces an earlier draft
#: ``waiting``  no reply yet: the model is being loaded or reads the prompt
#: ``thinking`` the model is reasoning (the reasoning itself is not passed on)
#: ``text``     the next piece of the answer
#: ``tick``     an internal call (routing, search terms) is making progress
#: A listener may raise a ``BaseException`` to abort the model call.
Listener = Callable[[str, str], None]

_listener: contextvars.ContextVar[Listener | None] = contextvars.ContextVar("crawllama_live_draft", default=None)


def current() -> Listener | None:
    return _listener.get()


@contextmanager
def listen(listener: Listener) -> Iterator[None]:
    token = _listener.set(listener)
    try:
        yield
    finally:
        _listener.reset(token)
