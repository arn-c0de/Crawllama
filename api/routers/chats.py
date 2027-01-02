"""Chats of the web UI: many saved conversations per principal."""
import asyncio
import logging
import threading
from collections import Counter
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from types import SimpleNamespace
from typing import Annotated, Literal, TypeVar

from fastapi import APIRouter, Depends, HTTPException, Query, status
from fastapi.responses import StreamingResponse
from pydantic import AfterValidator, BaseModel, Field
from starlette.types import Receive, Scope, Send

from api import runtime
from api.chat_runs import (
    ChatBusy,
    ChatCapacityReached,
    ChatRun,
    active_chat_ids,
    active_run,
    run_chat_mutation,
    start_run,
)
from api.chats import (
    MAX_CHATS,
    MAX_FOLDER_LENGTH,
    MAX_TITLE_LENGTH,
    MAX_VERSIONS,
    ChatLimitReached,
    ChatNotFound,
    ChatStorageFull,
    ChatStore,
    ChatStoreBusy,
)
from api.constants import MAX_QUERY_LENGTH
from api.dependencies import USER_WRITE, check_rate_limit, get_principal_id
from api.errors import http_errors, require_available
from cli.context_display import _count_session_tokens
from core.report_exporter import _build_markdown, _build_plaintext
from utils.private_files import RevisionConflict
from utils.validators import sanitize_query

logger = logging.getLogger("crawllama")
router = APIRouter(prefix="/chats", tags=["chats"])
T = TypeVar("T")

AUTHENTICATED = [Depends(check_rate_limit)]
_BUSY = "This chat is still being answered"
_MAX_CHAT_STREAMS = 64
_MAX_STREAMS_PER_PRINCIPAL = 8
_MAX_STREAMS_PER_CHAT = 4
_stream_lock = threading.Lock()
_streams: Counter[tuple[str, str]] = Counter()


class _ChatEventsResponse(StreamingResponse):
    """Reserve stream capacity before starting a run or writing response headers."""

    def __init__(self, principal_id: str, chat_id: str, get_run: Callable[[], ChatRun]) -> None:
        super().__init__(iter(()), media_type="application/x-ndjson", headers={"X-Accel-Buffering": "no"})
        self._key = principal_id, chat_id
        self._get_run = get_run

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        with _stream_lock:
            principal = self._key[0]
            principal_streams = sum(count for (owner, _), count in _streams.items() if owner == principal)
            if (
                _streams[self._key] >= _MAX_STREAMS_PER_CHAT
                or principal_streams >= _MAX_STREAMS_PER_PRINCIPAL
                or _streams.total() >= _MAX_CHAT_STREAMS
            ):
                raise HTTPException(429, "Too many open chat streams.", headers={"Retry-After": "5"})
            _streams[self._key] += 1
        try:
            self.body_iterator = self._get_run().stream()
            await super().__call__(scope, receive, send)
        finally:
            with _stream_lock:
                _streams[self._key] -= 1
                if not _streams[self._key]:
                    del _streams[self._key]


def _question(value: str) -> str:
    """Same checks as /query, but line breaks stay for the transcript."""
    text = sanitize_query(value.replace("\x00", "")).strip()
    if not text:
        raise ValueError("Message cannot be empty")
    return text


def _title(value: str) -> str:
    title = " ".join(value.split())
    if not title or not title.isprintable():
        raise ValueError("Title cannot be empty")
    return title


def _folder(value: str) -> str:
    folder = " ".join(value.split())
    if not folder.isprintable():
        raise ValueError("Invalid folder name")
    return folder


class ChatEdit(BaseModel):
    title: Annotated[str, AfterValidator(_title)] | None = Field(None, max_length=MAX_TITLE_LENGTH)
    pinned: bool | None = None
    folder: Annotated[str, AfterValidator(_folder)] | None = Field(
        None, max_length=MAX_FOLDER_LENGTH, description="Folder in the sidebar, empty for none"
    )


class VersionChoice(BaseModel):
    index: int = Field(..., ge=0, lt=MAX_VERSIONS)


class ChatMessage(BaseModel):
    text: Annotated[str, AfterValidator(_question)] = Field(..., min_length=1, max_length=MAX_QUERY_LENGTH)
    mode: Literal["auto", "low", "mid", "high", "offline"] = "auto"
    replace_from: str | None = Field(
        None, max_length=32, description="Id of an own message: drop it and everything after it first"
    )


@contextmanager
def _chat_errors(detail: str) -> Iterator[None]:
    with http_errors(detail):
        try:
            yield
        except ChatNotFound as exc:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "Chat not found") from exc
        except ChatLimitReached as exc:
            raise HTTPException(
                status.HTTP_409_CONFLICT, f"Limit of {MAX_CHATS} chats reached. Delete old chats first."
            ) from exc
        except ChatStorageFull as exc:
            raise HTTPException(
                status.HTTP_507_INSUFFICIENT_STORAGE, "Chat storage limit reached. Clear or delete old chats."
            ) from exc
        except ChatBusy as exc:
            raise HTTPException(status.HTTP_409_CONFLICT, _BUSY) from exc
        except ChatCapacityReached as exc:
            raise HTTPException(
                status.HTTP_429_TOO_MANY_REQUESTS, "Too many active chat answers.", headers={"Retry-After": "5"}
            ) from exc
        except (ChatStoreBusy, RevisionConflict) as exc:
            raise HTTPException(status.HTTP_409_CONFLICT, "The chat is in use. Try again.") from exc


def _store(principal_id: str = Depends(get_principal_id)) -> ChatStore:
    return ChatStore(require_available(runtime.sessions, "Chats not available").base_dir, principal_id)


async def _run(detail: str, func: Callable[..., T], *args, **kwargs) -> T:
    with _chat_errors(detail):
        return await asyncio.to_thread(func, *args, **kwargs)


@router.get("", dependencies=AUTHENTICATED)
async def list_chats(store: ChatStore = Depends(_store), principal_id: str = Depends(get_principal_id)):
    """All chats of the caller, newest first."""
    chats = await _run("Failed to list chats", store.list_all)
    running = active_chat_ids(principal_id)
    return {"chats": [{**chat, "running": chat["id"] in running} for chat in chats]}


@router.post("", dependencies=USER_WRITE, status_code=status.HTTP_201_CREATED)
async def create_chat(store: ChatStore = Depends(_store)):
    """Create an empty chat."""
    return await _run("Failed to create the chat", store.create)


@router.delete("", dependencies=USER_WRITE)
async def delete_all_chats(store: ChatStore = Depends(_store), principal_id: str = Depends(get_principal_id)):
    """Delete every chat of the caller."""
    with _chat_errors("Failed to delete the chats"):
        deleted = await run_chat_mutation(principal_id, None, lambda: asyncio.to_thread(store.delete_all))
    return {"deleted": deleted}


@router.get("/search", dependencies=AUTHENTICATED)
async def search_chats(q: str = Query(..., min_length=2, max_length=200), store: ChatStore = Depends(_store)):
    """Find chats by the text of their messages."""
    if len(q.strip()) < 2:
        return {"results": []}
    return {"results": await _run("Failed to search the chats", store.search, q)}


@router.get("/{chat_id}", dependencies=AUTHENTICATED)
async def get_chat(chat_id: str, store: ChatStore = Depends(_store), principal_id: str = Depends(get_principal_id)):
    """One chat with all messages."""
    # Check first: a run that ends during the read is then reported as
    # running once more instead of as finished without its answer.
    running = active_run(principal_id, chat_id) is not None
    return {**await _run("Failed to load the chat", store.get, chat_id), "running": running}


@router.patch("/{chat_id}", dependencies=USER_WRITE)
async def edit_chat(chat_id: str, request: ChatEdit, store: ChatStore = Depends(_store)):
    """Rename or pin a chat, or move it to a folder."""
    return await _run(
        "Failed to change the chat", store.edit, chat_id,
        title=request.title, pinned=request.pinned, folder=request.folder,
    )


@router.delete("/{chat_id}", dependencies=USER_WRITE)
async def delete_chat(chat_id: str, store: ChatStore = Depends(_store), principal_id: str = Depends(get_principal_id)):
    """Delete a chat and its agent context."""
    with _chat_errors("Failed to delete the chat"):
        await run_chat_mutation(principal_id, chat_id, lambda: asyncio.to_thread(store.delete, chat_id))
    return {"status": "success"}


@router.post("/{chat_id}/clear", dependencies=USER_WRITE)
async def clear_chat(chat_id: str, store: ChatStore = Depends(_store), principal_id: str = Depends(get_principal_id)):
    """Empty a chat (``/clear``), including memory if ``auto_clear_on_clear`` is set."""
    def clear() -> dict:
        with store.activity():
            agent = require_available(runtime.agent, "Agent not available")
            with runtime.agent_session(agent, store.session(chat_id)):
                counts = agent.clear_session()
            return {"chat": store.clear_messages(chat_id), "memory_entries": counts.get("memory_entries", 0)}

    with _chat_errors("Failed to clear the chat"):
        return await run_chat_mutation(
            principal_id, chat_id, lambda: runtime.run_agent_operation(clear, principal_id=principal_id)
        )


@router.post("/{chat_id}/messages", dependencies=USER_WRITE)
async def send_message(
    chat_id: str, request: ChatMessage,
    store: ChatStore = Depends(_store), principal_id: str = Depends(get_principal_id),
):
    """Ask a question. The reply streams progress events as newline-delimited JSON.

    Events: ``user`` (the saved question), ``step`` (progress), ``draft`` (unchecked
    text while the model writes), then ``done``
    (the saved answer) or ``error``. The answer is completed and saved even if
    the client disconnects.
    """
    require_available(runtime.agent, "Agent not available")
    await _run("Failed to load the chat", store.get, chat_id)
    def start() -> ChatRun:
        with _chat_errors("Failed to start the answer"):
            return start_run(store, principal_id, chat_id, request.text, request.mode, request.replace_from)

    return _ChatEventsResponse(principal_id, chat_id, start)


@router.post("/{chat_id}/messages/{message_id}/version", dependencies=USER_WRITE)
async def choose_version(
    chat_id: str, message_id: str, request: VersionChoice,
    store: ChatStore = Depends(_store), principal_id: str = Depends(get_principal_id),
):
    """Show another version of an edited or repeated question, with all that followed it."""
    with _chat_errors("Failed to change the version"):
        chat = await run_chat_mutation(
            principal_id, chat_id,
            lambda: asyncio.to_thread(store.switch_version, chat_id, message_id, request.index),
        )
    return {**chat, "running": False}


@router.get("/{chat_id}/events", dependencies=AUTHENTICATED)
async def follow_chat(chat_id: str, principal_id: str = Depends(get_principal_id)):
    """Follow an answer in progress, for example after reloading the page."""
    run = active_run(principal_id, chat_id)
    if run is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "No answer in progress")
    return _ChatEventsResponse(principal_id, chat_id, lambda: run)


@router.post("/{chat_id}/stop", dependencies=USER_WRITE)
async def stop_chat(chat_id: str, principal_id: str = Depends(get_principal_id)):
    """Stop an answer. An Ollama call ends at once, a download or cloud request finishes first."""
    run = active_run(principal_id, chat_id)
    if run is not None:
        run.cancel()
    return {"stopping": run is not None}


@router.get("/{chat_id}/context", dependencies=AUTHENTICATED)
async def chat_context(chat_id: str, store: ChatStore = Depends(_store)):
    """Context usage of a chat (``/status``)."""
    agent = require_available(runtime.agent, "Agent not available")

    def usage() -> dict:
        session = store.session(chat_id)
        conversation, results = _count_session_tokens(
            SimpleNamespace(session=session, context_manager=agent.context_manager)
        )
        return {
            "conversation_tokens": conversation,
            "search_result_tokens": results,
            "max_tokens": max(1, agent.context_manager.prompt_budget),
            "turns": len(session.conversation_history),
            "max_turns": session.max_history,
            "search_results": len(session.last_search_results),
        }

    return await _run("Failed to read the context", usage)


@router.get("/{chat_id}/messages/{message_id}/report", dependencies=AUTHENTICATED)
async def export_report(
    chat_id: str, message_id: str, format: Literal["md", "txt"] = "md",  # noqa: A002 - the query parameter's public name
    store: ChatStore = Depends(_store),
):
    """One answer as a report file (``/export-report``)."""
    question, message = await _run("Failed to export the report", store.message, chat_id, message_id)
    build = _build_markdown if format == "md" else _build_plaintext
    created = message["created"]
    stamp = created[:19].replace("-", "").replace(":", "").replace("T", "-")
    return {
        "filename": f"report-{stamp}.{format}",
        "content": build(" ".join(question.split()), message["content"], created[:19].replace("T", " ")),
    }
