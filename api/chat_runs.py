"""Answer chat messages in the background and report the progress live.

A run belongs to the server, not to the HTTP request: closing the tab neither
stops the answer nor loses it. Progress events come from :mod:`core.telemetry`,
which reports tool names and timings but never queries or page content.
"""
from __future__ import annotations

import asyncio
import json
import logging
import threading
import time
from collections.abc import AsyncIterator, Callable, Coroutine
from typing import Any, TypeVar

from api import runtime
from api.chats import ChatNotFound, ChatStorageFull, ChatStore, ChatStoreBusy, new_message
from api.worker_queue import WorkerQueueFull
from cli.ollama import fetch_local_ollama_models, is_installed
from cli.providers import configured_provider
from core import live_draft, live_sources, telemetry
from core.agent.constants import DEFAULT_HISTORY_CHARS, is_failure_answer
from core.agent.result_selection import result_url
from core.agent.routing import route_query
from core.agent.session_checkpoint import session_checkpoint
from tools.documents import PASSAGE_CHARS, collect_passages
from utils.patterns import strip_control_chars
from utils.sanitize import redact_urls_in_text, sanitize_url_for_reference

logger = logging.getLogger("crawllama")

# Chat mode -> keyword arguments of route_query()
MODES: dict[str, dict[str, Any]] = {
    "auto": {},
    "low": {"force_complexity": "low"},
    "mid": {"force_complexity": "mid"},
    "high": {"force_complexity": "high"},
    "offline": {"use_web": False},
}
MAX_SOURCES = 50
_MAX_SNIPPET = 400
_MAX_PASSAGES = 20
_MAX_PROGRESS_EVENTS = 128
_MAX_LIVE_SOURCES = 60
_MAX_DRAFT_CHARS = 200_000
_DRAFT_INTERVAL_SECONDS = 0.08
_WAITING_NOTICE_SECONDS = 2
MAX_ACTIVE_RUNS = 32
MAX_ACTIVE_RUNS_PER_PRINCIPAL = 2
T = TypeVar("T")
# A proxy may drop a silent connection while a slow model is answering.
_KEEPALIVE_SECONDS = 15
# AdaptiveQueryProcessor replaces an exception with this text
_ADAPTIVE_FAILURE = "Error processing query."
# Steps worth listing below a finished answer
_SAVED_STEPS = frozenset({"tool", "escalated", "llm"})
_MAX_SAVED_STEPS = 40


class RunCancelled(BaseException):
    """Stops the worker at its next progress event.

    Not an ``Exception``: the agent's error handling (fallbacks, retries)
    would otherwise treat a stop request as a failed tool and carry on.
    """


class ChatBusy(RuntimeError):
    """A conflicting run or edit is in progress."""


class ChatCapacityReached(RuntimeError):
    """The background queue cannot accept another answer."""


class ChatRun:
    """One answer in progress and the browsers following it."""

    def __init__(self, user_message: dict[str, Any], mode: str):
        self.user_message = user_message
        self.mode = mode
        self.events: list[dict[str, Any]] = []
        self.finished = False
        self.task: asyncio.Task | None = None
        self._loop = asyncio.get_running_loop()
        self._changed = asyncio.Event()
        self._cancelled = threading.Event()
        # Held by whoever finishes the run: the worker, or a stop before it began.
        self._claim = threading.Lock()
        self._queued = False
        self._started = time.monotonic()
        self._progress_events = 0
        self.timeline: list[dict[str, Any]] = []  # finished work, saved with the answer
        self._found_urls: set[str] = set()
        # Worker side: text not handed over yet
        self._pending_draft: list[str] = []
        self._draft_chars = 0
        self._draft_sent = 0.0
        self._thinking = False
        self._waiting_since: float | None = None  # None: not waiting, or already reported
        self._model_silent = False
        # Event loop side: the answer so far, and how many were started
        self.draft = ""
        self.draft_number = 0

    # Called from the worker thread
    def publish(self, event: dict[str, Any]) -> None:
        self._loop.call_soon_threadsafe(self._add, {**event, "at": round(time.monotonic() - self._started, 1)})

    def check(self) -> None:
        if self._cancelled.is_set():
            raise RunCancelled

    def on_telemetry(self, name: str, attributes: dict, _started: int, duration: int, status: str, _error) -> None:
        self.check()
        event: dict[str, Any]
        if name == "tool.started":
            event = {"type": "step", "step": "tool", "name": str(attributes.get("gen_ai.tool.name", ""))[:120]}
        elif name == "adaptive.escalated":
            event = {"type": "step", "step": "escalated", "name": str(attributes.get("to", ""))[:120]}
        elif name == "llm.completed":
            self._flush_draft()
            event = {"type": "step", "step": "llm", "seconds": round(duration / 1e9, 1)}
        else:
            return
        self._publish_step(event)

    def on_draft(self, event: str, text: str) -> None:
        """Listener for :mod:`core.live_draft`; also where a stop takes effect at once."""
        self.check()
        if event != "waiting":
            self._model_silent = False
        if event == "start":
            self._pending_draft.clear()
            self._draft_chars = 0
            self._thinking = False
            self._loop.call_soon_threadsafe(self._start_draft)
        elif event == "waiting":
            self._report_waiting()
        elif event == "thinking" and not self._thinking:
            self._thinking = True
            self._publish_step({"type": "step", "step": "thinking"})
        elif event == "text" and text and self._draft_chars < _MAX_DRAFT_CHARS:
            fragment = text[:_MAX_DRAFT_CHARS - self._draft_chars]
            self._pending_draft.append(fragment)
            self._draft_chars += len(fragment)
            if time.monotonic() - self._draft_sent >= _DRAFT_INTERVAL_SECONDS:
                self._flush_draft()

    def on_sources(self, results: list[dict[str, Any]]) -> None:
        """Listener for :mod:`core.live_sources`: pages not reported before, cleaned like saved sources."""
        found = []
        for source in _sources(results):
            if source["url"] not in self._found_urls and len(self._found_urls) < _MAX_LIVE_SOURCES:
                self._found_urls.add(source["url"])
                found.append({"url": source["url"], "title": source["title"]})
        if found:
            self.publish({"type": "sources", "found": found})

    def _report_waiting(self) -> None:
        """One step per model call that stays silent for long."""
        if not self._model_silent:
            self._model_silent = True
            self._waiting_since = time.monotonic()
        elif self._waiting_since is not None and time.monotonic() - self._waiting_since >= _WAITING_NOTICE_SECONDS:
            self._waiting_since = None
            self._publish_step({"type": "step", "step": "waiting"})

    def _flush_draft(self) -> None:
        if self._pending_draft:
            self._loop.call_soon_threadsafe(self._extend_draft, "".join(self._pending_draft))
            self._pending_draft.clear()
            self._draft_sent = time.monotonic()

    def _publish_step(self, event: dict[str, Any]) -> None:
        if self._progress_events < _MAX_PROGRESS_EVENTS:
            self._progress_events += 1
            self.publish(event)
            if event["step"] in _SAVED_STEPS and len(self.timeline) < _MAX_SAVED_STEPS:
                self.timeline.append({key: value for key, value in event.items() if key != "type"})

    # Called on the event loop
    def _start_draft(self) -> None:
        self.draft = ""
        self.draft_number += 1
        self._wake()

    def _extend_draft(self, text: str) -> None:
        self.draft += text[:max(0, _MAX_DRAFT_CHARS - len(self.draft))]
        self._wake()

    def _add(self, event: dict[str, Any]) -> None:
        self.events.append(event)
        self._wake()

    def _wake(self) -> None:
        changed, self._changed = self._changed, asyncio.Event()
        changed.set()

    def claim(self) -> bool:
        return self._claim.acquire(blocking=False)

    def enqueue(self) -> None:
        """The question is saved. From here on a stop may end the waiting."""
        if self._cancelled.is_set() and self.claim():
            raise asyncio.CancelledError
        self._queued = True

    def cancel(self) -> None:
        """Stop now if still waiting for the agent, else at the next progress event."""
        self._cancelled.set()
        if self._queued and self.task is not None and self.claim():
            self.task.cancel()

    @property
    def cancelled(self) -> bool:
        return self._cancelled.is_set()

    def finish(self) -> None:
        self.finished = True
        self._wake()

    async def stream(self) -> AsyncIterator[str]:
        """All events so far and then live ones, as newline-delimited JSON.

        The draft is sent as what this client has not seen yet. A slow client
        gets fewer, longer pieces, and a late one the whole text at once.
        """
        sent = 0
        number = length = 0
        while True:
            while sent < len(self.events):
                yield json.dumps(self.events[sent], ensure_ascii=False) + "\n"
                sent += 1
            if self.finished:
                return
            if (number, length) != (self.draft_number, len(self.draft)):
                reset = number != self.draft_number
                start = 0 if reset else length
                number, length = self.draft_number, len(self.draft)
                yield json.dumps({"type": "draft", "text": self.draft[start:], "reset": reset}, ensure_ascii=False) + "\n"
                continue
            try:
                await asyncio.wait_for(self._changed.wait(), _KEEPALIVE_SECONDS)
            except TimeoutError:
                yield "\n"


_runs: dict[tuple[str, str], ChatRun] = {}
_mutations: dict[tuple[str, str | None], asyncio.Task] = {}


def active_run(principal_id: str, chat_id: str) -> ChatRun | None:
    return _runs.get((principal_id, chat_id))


def active_chat_ids(principal_id: str) -> set[str]:
    return {chat_id for owner, chat_id in _runs if owner == principal_id}


def _check_idle(principal_id: str, chat_id: str | None) -> None:
    if chat_id is None:
        if active_chat_ids(principal_id) or any(owner == principal_id for owner, _ in _mutations):
            raise ChatBusy
    elif (
        active_run(principal_id, chat_id)
        or (principal_id, chat_id) in _mutations
        or (principal_id, None) in _mutations
    ):
        raise ChatBusy


async def run_chat_mutation(
    principal_id: str, chat_id: str | None, operation: Callable[[], Coroutine[Any, Any, T]]
) -> T:
    """Reserve the affected chats until the dispatched mutation actually finishes."""
    key = principal_id, chat_id
    _check_idle(*key)
    task = asyncio.create_task(operation())
    _mutations[key] = task

    def finished(completed: asyncio.Task) -> None:
        _mutations.pop(key, None)
        if not completed.cancelled():
            completed.exception()

    task.add_done_callback(finished)
    return await asyncio.shield(task)


def start_run(store: ChatStore, principal_id: str, chat_id: str, text: str, mode: str,
              replace_from: str | None) -> ChatRun:
    """Reserve a background answer before performing any further work."""
    _check_idle(principal_id, chat_id)
    if len(_runs) >= MAX_ACTIVE_RUNS or len(active_chat_ids(principal_id)) >= MAX_ACTIVE_RUNS_PER_PRINCIPAL:
        raise ChatCapacityReached
    run = ChatRun(new_message("user", text), mode)
    _runs[principal_id, chat_id] = run
    run.task = asyncio.create_task(_execute(run, store, principal_id, chat_id, replace_from))
    return run


async def drain_chat_runs() -> None:
    """Cancel this event loop's chat runs before retiring the agent."""
    loop = asyncio.get_running_loop()
    runs = [run for run in _runs.values() if run.task is not None and run.task.get_loop() is loop]
    for run in runs:
        run.cancel()
    mutations = [task for task in _mutations.values() if task.get_loop() is loop]
    await asyncio.gather(*(run.task for run in runs if run.task), *mutations, return_exceptions=True)


async def _execute(run: ChatRun, store: ChatStore, principal_id: str, chat_id: str, replace_from: str | None) -> None:
    def save_question():
        with store.other_chat_activity():
            return store.append_turn(chat_id, run.user_message, replace_from=replace_from)

    def save_cancellation(message):
        with store.other_chat_activity():
            store.require_pending(chat_id, run.user_message["id"])
            return store.append(chat_id, message)

    try:
        try:
            # Saving the question first keeps it even when the agent is busy for long.
            summary = await asyncio.to_thread(save_question)
            run.publish({"type": "user", "message": run.user_message, "chat": summary})
            run.enqueue()
            await runtime.run_agent_operation(_answer, run, store, chat_id, principal_id=principal_id)
        except asyncio.CancelledError:
            if not run.cancelled:
                raise  # server shutdown
            message = new_message("assistant", "", error="cancelled")
            chat = await asyncio.to_thread(save_cancellation, message)
            run.publish({"type": "done", "message": message, "chat": chat})
    except ChatNotFound:
        run.publish({"type": "error", "error": "not_found"})
    except (ChatStoreBusy, WorkerQueueFull):
        run.publish({"type": "error", "error": "busy"})
    except ChatStorageFull:
        run.publish({"type": "error", "error": "storage_limit"})
    except Exception as exc:
        logger.error("Chat run failed (%s)", type(exc).__name__)
        run.publish({"type": "error", "error": "failed"})
    finally:
        _runs.pop((principal_id, chat_id), None)
        # Queued behind the events published above.
        run._loop.call_soon(run.finish)


def _answer(run: ChatRun, store: ChatStore, chat_id: str) -> None:
    """Worker thread, holding the agent lock: answer in the chat's own session."""
    if not run.claim():
        return  # stopped while waiting
    with store.activity():
        store.require_pending(chat_id, run.user_message["id"])
        _answer_current_turn(run, store, chat_id)


def _answer_current_turn(run: ChatRun, store: ChatStore, chat_id: str) -> None:
    agent = runtime.agent
    if agent is None:
        raise RuntimeError("Agent not available")
    default_session = agent.session
    try:
        agent.session = store.session(
            chat_id, context_limit=getattr(agent, "context_limit_small", DEFAULT_HISTORY_CHARS), persist_rebuild=True,
        )
        rollback = session_checkpoint(agent)
        started = time.monotonic()
        previous_results = agent.session.last_search_results
        sink = telemetry.set_sink(run.on_telemetry)
        try:
            run.check()
            run.publish({"type": "step", "step": "started"})
            with live_draft.listen(run.on_draft), live_sources.listen(run.on_sources), collect_passages() as passages:
                result = route_query(
                    agent, runtime.adaptive_query_processor, " ".join(run.user_message["content"].split()),
                    **MODES[run.mode],
                )
            run.check()
            message = _assistant_message(run, agent, result, previous_results, time.monotonic() - started)
            if passages and not message.get("error"):
                message["passages"] = _passages(passages)
            if run.timeline and not message.get("error"):
                message["timeline"] = run.timeline
        except RunCancelled:
            message = new_message("assistant", "", error="cancelled")
        except Exception as exc:
            logger.error("Chat query failed (%s)", type(exc).__name__)
            message = new_message("assistant", "", error=_diagnose(agent))
        finally:
            telemetry.reset_sink(sink)

        if message.get("error") and rollback:
            rollback()
            rollback = None
        try:
            summary = store.append(chat_id, message)
        except Exception:
            if rollback:
                rollback()
            raise
        run.publish({"type": "done", "message": message, "chat": summary})
    finally:
        agent.session = default_session


def _assistant_message(run: ChatRun, agent, result: dict[str, Any], previous_results: list, elapsed: float) -> dict:
    answer = strip_control_chars(result["answer"])
    if not answer.strip() or is_failure_answer(answer) or answer.startswith(_ADAPTIVE_FAILURE):
        return new_message("assistant", "", error=_diagnose(agent))
    strategy, metadata = result["strategy"], result["metadata"]
    report = {
        "complexity": strategy["complexity"],
        "agent": strategy["agent_type"],
        "reasoning": [str(reason) for reason in strategy["reasoning"]],
        "confidence": result.get("confidence"),
        "attempts": metadata["attempts"],
        "escalations": metadata.get("escalation_history") or [],
        "fallback": metadata.get("fallback"),
        "degraded": metadata.get("degraded", False),
        "steps": result.get("steps"),
        "search_queries": result.get("search_queries") or [],
        "elapsed": round(elapsed, 2),
        "model": str(getattr(getattr(agent, "llm", None), "model", "")),
        "mode": run.mode,
        "cached": getattr(agent, "last_query_cached", False) is True,
    }
    message = new_message("assistant", answer, report=report)
    results = agent.session.last_search_results
    if results and results is not previous_results:
        message["sources"] = _sources(results)
    return message


def _sources(results: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Numbered as the agent numbers them, so "source 2" means the same result."""
    sources = []
    for number, result in enumerate(results[:MAX_SOURCES], 1):
        url = result_url(result) if isinstance(result, dict) else None
        if url and url.startswith(("https://", "http://")):
            url = sanitize_url_for_reference(url)
            if not url.startswith(("https://", "http://")):
                continue
            title = redact_urls_in_text(str(result.get("title") or url), for_sharing=True)
            snippet = redact_urls_in_text(str(result.get("snippet") or ""), for_sharing=True)
            sources.append({
                "number": number, "url": url,
                "title": strip_control_chars(title),
                "snippet": strip_control_chars(snippet)[:_MAX_SNIPPET],
            })
    return sources


def _passages(results: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Document passages the answer is based on, numbered as the model saw them."""
    return [
        {
            "number": number,
            "name": strip_control_chars(str((result.get("metadata") or {}).get("source", "unknown")))[:200],
            "text": strip_control_chars(str(result.get("text") or ""))[:PASSAGE_CHARS],
        }
        for number, result in enumerate(results[:_MAX_PASSAGES], 1)
    ]


def _diagnose(agent) -> str:
    """Why no answer came back: a fixed code, never exception text."""
    config = getattr(agent, "config", None)
    if not isinstance(config, dict) or configured_provider(config) != "ollama":
        return "failed"
    models, error = fetch_local_ollama_models(config)
    if error:
        return "llm_unavailable"
    model = str(config.get("llm", {}).get("model") or "")
    if not is_installed(model, models):
        return "model_missing"
    return "failed"
