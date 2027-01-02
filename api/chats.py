"""Saved chats of the web UI: one transcript and one agent session per chat.

Layout below ``PrincipalSessions.base_dir``::

    chats/<principal hash>/<chat id>.json          transcript shown in the browser
    chats/<principal hash>/<chat id>.session.json  context the agent continues from

The agent session keeps only the last turns as context-sized excerpts, so the
full answers, their sources and the routing details live in the transcript.
"""
from __future__ import annotations

import json
import re
import uuid
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path
from threading import Lock, RLock
from typing import Any
from weakref import WeakValueDictionary

from filelock import FileLock, Timeout

from api.sessions import principal_file_name
from core.agent.constants import DEFAULT_HISTORY_CHARS
from core.agent.session import SessionManager
from utils.private_files import chmod_quietly, open_private_regular, regular_file_revision, write_private_bytes
from utils.units import BYTES_PER_MB

MAX_CHATS = 1000
MAX_TITLE_LENGTH = 120
MAX_FOLDER_LENGTH = 40
MAX_VERSIONS = 5  # of one question, the one on screen included
MAX_TRANSCRIPT_BYTES = 4 * BYTES_PER_MB
MAX_PRINCIPAL_TRANSCRIPT_BYTES = 64 * BYTES_PER_MB
_AUTO_TITLE_LENGTH = 60
_LOCK_TIMEOUT = 10
_MAX_SEARCH_HITS = 100
_SNIPPET_BEFORE = 24
_SNIPPET_AFTER = 80
_CHAT_ID = re.compile(r"[0-9a-f]{32}")
_SUMMARY_KEYS = ("id", "title", "pinned", "created", "updated")
_CONTEXT_REBUILD = "_context_rebuild"
_VERSIONS = "_versions"


class ChatNotFound(LookupError):
    """No such chat (or message) for this principal."""


class ChatLimitReached(RuntimeError):
    """The principal already stores :data:`MAX_CHATS` chats."""


class ChatStorageFull(RuntimeError):
    """The chat or its owner has reached the transcript storage limit."""


# Chat directories whose activity lock this process holds
_answering: set[Path] = set()
_activity_guards: WeakValueDictionary[Path, RLock] = WeakValueDictionary()
_activity_registry_lock = Lock()


def _activity_guard(path: Path) -> RLock:
    with _activity_registry_lock:
        guard = _activity_guards.get(path)
        if guard is None:
            guard = _activity_guards[path] = RLock()
        return guard


class ChatStoreBusy(RuntimeError):
    """Another process holds the principal's chat lock."""


def now() -> str:
    return datetime.now(UTC).isoformat(timespec="milliseconds")


def new_message(role: str, content: str, **fields: Any) -> dict[str, Any]:
    return {"id": uuid.uuid4().hex, "role": role, "content": content, "created": now(), **fields}


def title_from(text: str) -> str:
    """First line of a question, cut at a word boundary."""
    line = " ".join(text.split())
    if len(line) <= _AUTO_TITLE_LENGTH:
        return line
    cut = line[:_AUTO_TITLE_LENGTH]
    return f"{cut.rsplit(' ', 1)[0] if ' ' in cut else cut}…"


def _summary(chat: dict[str, Any]) -> dict[str, Any]:
    return {
        **{key: chat[key] for key in _SUMMARY_KEYS},
        "folder": chat.get("folder") or "", "message_count": len(chat["messages"]),
    }


def _keep_version(tail: list[dict[str, Any]], message: dict[str, Any]) -> list[list[dict[str, Any]] | None]:
    """The versions of a question once *message* takes the place of *tail*.

    One entry per version in the order they were written: the messages from the
    question to the end of the chat, or None for the version in the transcript.
    *message* gets its public position, ``{"index": 1, "count": 2}``.
    """
    first = dict(tail[0])
    versions = first.pop(_VERSIONS, None) or [None]
    first.pop("version", None)
    versions = [[first, *tail[1:]] if version is None else version for version in versions]
    versions = [*versions[-(MAX_VERSIONS - 1):], None]
    message["version"] = {"index": len(versions) - 1, "count": len(versions)}
    return versions


def _drop_versions(chat: dict[str, Any]) -> bool:
    """Give up the earlier versions of all questions. Tells whether there were any."""
    found = False
    for message in chat["messages"]:
        found = message.pop(_VERSIONS, None) is not None or found
        message.pop("version", None)
    return found


def _valid_chat(data: object, chat_id: str) -> bool:
    return (
        isinstance(data, dict) and data.get("id") == chat_id
        and all(isinstance(data.get(key), str) for key in ("title", "created", "updated"))
        and isinstance(data.get("pinned"), bool)
        and isinstance(data.get("messages"), list)
        and all(isinstance(m, dict) and isinstance(m.get("id"), str) and isinstance(m.get("content"), str)
                for m in data["messages"])
    )


class ChatStore:
    """Chats of one principal. Every method is blocking: call it in a worker thread."""

    def __init__(self, sessions_dir: Path, principal_id: str):
        name = Path(principal_file_name(principal_id)).stem
        self.directory = sessions_dir / "chats" / name
        self._principal_name = name

    # ---------- files ----------

    def _path(self, chat_id: str) -> Path:
        # The id becomes a file name: accept only what create() generates.
        if not _CHAT_ID.fullmatch(chat_id):
            raise ChatNotFound(chat_id)
        return self.directory / f"{chat_id}.json"

    def _session_path(self, chat_id: str) -> Path:
        return self._path(chat_id).with_suffix(".session.json")

    @contextmanager
    def activity(self) -> Iterator[None]:
        """Coordinate transcript and session changes across API workers."""
        self.directory.mkdir(mode=0o700, parents=True, exist_ok=True)
        lock = FileLock(self.directory / ".answer.lock", timeout=0, mode=0o600)
        guard = _activity_guard(self.directory)
        with guard:
            try:
                lock.acquire()
            except Timeout as exc:
                raise ChatStoreBusy("Chats are busy") from exc
            _answering.add(self.directory)
        try:
            yield
        finally:
            with guard:
                _answering.remove(self.directory)
                lock.release()

    @contextmanager
    def other_chat_activity(self) -> Iterator[None]:
        """Like :meth:`activity`, for changing a chat while this process answers another one.

        While this process holds the lock no other API worker can answer, and
        within the process ``api.chat_runs`` reserves each chat.
        """
        with _activity_guard(self.directory):
            if self.directory in _answering:
                # The owner must wait for the mutation before releasing the file lock.
                yield
            else:
                with self.activity():
                    yield

    @contextmanager
    def _locked(self) -> Iterator[None]:
        self.directory.mkdir(mode=0o700, parents=True, exist_ok=True)
        for directory in (self.directory.parent, self.directory):
            chmod_quietly(directory, 0o700)  # transcripts hold queries and results (PII)
        try:
            with FileLock(self.directory / ".lock", timeout=_LOCK_TIMEOUT, mode=0o600):
                yield
        except Timeout as exc:
            raise ChatStoreBusy("Chats are busy") from exc

    def _read(self, chat_id: str) -> dict[str, Any]:
        try:
            with open(self._path(chat_id), "rb", opener=open_private_regular) as stream:
                body = stream.read(MAX_TRANSCRIPT_BYTES + 1)
        except FileNotFoundError:
            raise ChatNotFound(chat_id) from None
        if len(body) > MAX_TRANSCRIPT_BYTES:
            raise ChatStorageFull("Chat exceeds its storage limit")
        try:
            data = json.loads(body)
        except RecursionError as exc:
            raise ValueError("Unreadable chat file") from exc
        if not _valid_chat(data, chat_id):
            raise ValueError("Unreadable chat file")
        return data

    def _write(self, chat: dict[str, Any]) -> None:
        """Check storage quotas under the same lock as the atomic replacement."""
        body = json.dumps(chat, ensure_ascii=False, allow_nan=False, separators=(",", ":")).encode("utf-8")
        if len(body) > MAX_TRANSCRIPT_BYTES:
            raise ChatStorageFull("Chat exceeds its storage limit")
        path = self._path(chat["id"])
        revision = regular_file_revision(path)
        before = revision.size if revision else 0
        if len(body) > before:
            total = len(body)
            for other_id in self.ids():
                if other_id == chat["id"]:
                    continue
                try:
                    other = regular_file_revision(self._path(other_id))
                except OSError:
                    continue  # unusable files count towards MAX_CHATS
                if other is not None:
                    total += other.size
            if total > MAX_PRINCIPAL_TRANSCRIPT_BYTES:
                raise ChatStorageFull("Chat storage limit reached")
        write_private_bytes(path, body)

    def _update(self, chat_id: str, change: Callable[[dict[str, Any]], Any], *, touch: bool = True) -> dict[str, Any]:
        with self._locked():
            chat = self._read(chat_id)
            change(chat)
            if touch:
                chat["updated"] = now()
            try:
                self._write(chat)
            except ChatStorageFull:
                # Earlier versions are a convenience: a new message comes first.
                if not _drop_versions(chat):
                    raise
                self._write(chat)
            return chat

    def ids(self) -> list[str]:
        if not self.directory.is_dir():
            return []
        return [path.stem for path in self.directory.glob("*.json") if _CHAT_ID.fullmatch(path.stem)]

    # ---------- chats ----------

    def list_all(self) -> list[dict[str, Any]]:
        """Summaries, newest first. One damaged file does not hide the others."""
        chats = []
        for chat_id in self.ids():
            try:
                chats.append(_summary(self._read(chat_id)))
            except (ChatNotFound, ChatStorageFull, OSError, ValueError):
                continue
        return sorted(chats, key=lambda chat: chat["updated"], reverse=True)

    def search(self, text: str) -> list[dict[str, str]]:
        """Chats with a message containing *text*, newest first, with the words around the match."""
        pattern = re.compile(re.escape(" ".join(text.split())), re.IGNORECASE)
        found = []
        for chat_id in self.ids():
            try:
                chat = self._read(chat_id)
            except (ChatNotFound, ChatStorageFull, OSError, ValueError):
                continue
            for message in chat["messages"]:
                content = " ".join(message["content"].split())
                if match := pattern.search(content):
                    start = max(0, match.start() - _SNIPPET_BEFORE)
                    end = match.end() + _SNIPPET_AFTER
                    snippet = f"{'…' if start else ''}{content[start:end]}{'…' if end < len(content) else ''}"
                    found.append((chat["updated"], {"id": chat_id, "snippet": snippet}))
                    break
        return [hit for _, hit in sorted(found, key=lambda item: item[0], reverse=True)[:_MAX_SEARCH_HITS]]

    def get(self, chat_id: str) -> dict[str, Any]:
        return self._public(self._read(chat_id))

    @staticmethod
    def _public(chat: dict[str, Any]) -> dict[str, Any]:
        """Without the internal notes and the text of other versions."""
        chat.pop(_CONTEXT_REBUILD, None)
        for message in chat["messages"]:
            message.pop(_VERSIONS, None)
        return chat

    def create(self) -> dict[str, Any]:
        with self._locked():
            if len(self.ids()) >= MAX_CHATS:
                raise ChatLimitReached
            created = now()
            chat = {
                "id": uuid.uuid4().hex, "title": "", "pinned": False,
                "created": created, "updated": created, "messages": [],
            }
            self._write(chat)
            return chat

    def edit(
        self, chat_id: str, *, title: str | None = None, pinned: bool | None = None, folder: str | None = None,
    ) -> dict[str, Any]:
        def change(chat):
            if title is not None:
                chat["title"] = title
            if pinned is not None:
                chat["pinned"] = pinned
            if folder is not None:
                chat["folder"] = folder
        # Renaming an old chat must not move it to the top of the list.
        return _summary(self._update(chat_id, change, touch=False))

    def delete(self, chat_id: str) -> None:
        with self.other_chat_activity(), self._locked():
            self._delete(chat_id)

    def delete_all(self) -> int:
        with self.activity(), self._locked():
            ids = self.ids()
            for chat_id in ids:
                self._delete(chat_id)
            return len(ids)

    def _delete(self, chat_id: str) -> None:
        path = self._path(chat_id)
        if not path.exists() and not path.is_symlink():
            raise ChatNotFound(chat_id)
        session = self._session_path(chat_id)
        # The transcript goes last, so a failed delete stays visible.
        session.unlink(missing_ok=True)
        Path(f"{session.absolute()}.lock").unlink(missing_ok=True)
        path.unlink()

    # ---------- messages ----------

    def append(self, chat_id: str, message: dict[str, Any]) -> dict[str, Any]:
        return self.append_turn(chat_id, message)

    def append_turn(
        self, chat_id: str, message: dict[str, Any], *, replace_from: str | None = None,
    ) -> dict[str, Any]:
        """Persist a replacement and its new question as a single transaction.

        What is replaced stays available through :meth:`switch_version`.
        """
        def change(chat):
            messages = chat["messages"]
            stored = message
            if replace_from is not None:
                for index, previous in enumerate(messages):
                    if previous["id"] == replace_from and previous["role"] == "user":
                        versions = _keep_version(messages[index:], message)
                        stored = {**message, _VERSIONS: versions}
                        del messages[index:]
                        chat[_CONTEXT_REBUILD] = True
                        break
                else:
                    raise ChatNotFound(replace_from)
            messages.append(stored)
            if not chat["title"] and message["role"] == "user":
                chat["title"] = title_from(message["content"])

        return _summary(self._update(chat_id, change))

    def switch_version(self, chat_id: str, message_id: str, index: int) -> dict[str, Any]:
        """Show version *index* of a question, with everything that followed it then."""
        def change(chat):
            messages = chat["messages"]
            position = next((i for i, message in enumerate(messages) if message["id"] == message_id), None)
            versions = messages[position].get(_VERSIONS) if position is not None else None
            if not versions or not 0 <= index < len(versions):
                raise ChatNotFound(message_id)
            wanted = versions[index]
            if wanted is None:
                return  # already shown
            first = dict(messages[position])
            del first[_VERSIONS]
            first.pop("version", None)
            versions = [[first, *messages[position + 1:]] if version is None else version for version in versions]
            versions[index] = None
            messages[position:] = [
                {**wanted[0], _VERSIONS: versions, "version": {"index": index, "count": len(versions)}}, *wanted[1:],
            ]
            chat[_CONTEXT_REBUILD] = True

        with self.other_chat_activity():
            return self._public(self._update(chat_id, change))

    def clear_messages(self, chat_id: str) -> dict[str, Any]:
        return _summary(self._update(chat_id, lambda chat: chat["messages"].clear()))

    def require_pending(self, chat_id: str, message_id: str) -> None:
        messages = self._read(chat_id)["messages"]
        if not messages or messages[-1]["id"] != message_id:
            raise ChatStoreBusy("The chat has changed")

    def message(self, chat_id: str, message_id: str) -> tuple[str, dict[str, Any]]:
        """An answer together with the question it belongs to."""
        question = ""
        for message in self._read(chat_id)["messages"]:
            if message["id"] == message_id and message["role"] == "assistant":
                return question, message
            if message["role"] == "user":
                question = message["content"]
        raise ChatNotFound(message_id)

    # ---------- agent context ----------

    def session(
        self, chat_id: str, *, context_limit: int = DEFAULT_HISTORY_CHARS, persist_rebuild: bool = False,
    ) -> SessionManager:
        """Load the context, rebuilding any pending edit. Writes require the activity lock."""
        chat = self._read(chat_id)
        session = SessionManager(
            session_file=self._session_path(chat_id), cache_namespace=f"{self._principal_name}:{chat_id}"
        )
        session.refresh_if_changed()
        if chat.get(_CONTEXT_REBUILD):
            rebuild_history(session, chat["messages"], context_limit)
            if persist_rebuild:
                if not session.save():
                    raise OSError("Could not save rebuilt chat context")
                self._update(chat_id, lambda latest: latest.pop(_CONTEXT_REBUILD, None), touch=False)
        return session


def rebuild_history(session: SessionManager, messages: list[dict[str, Any]], context_limit: int) -> None:
    """Reset the agent context to the turns left in a transcript.

    "Source 2" keeps meaning what the page shows: the sources of the latest
    search that is left.
    """
    session.clear_state()
    question = None
    sources: list[dict[str, Any]] = []
    for message in messages:
        if message["role"] == "user":
            question = message["content"]
        elif question is not None:
            sources = message.get("sources") or sources
            if not message.get("error"):
                session.record_history(question, message["content"], context_limit)
            question = None
    if sources:
        # Results without a web address are not saved: leave their numbers empty.
        known = {source["number"]: source for source in sources}
        session.last_search_results = [
            {key: known[number][key] for key in ("title", "url", "snippet")} if number in known else {"title": "", "url": ""}
            for number in range(1, max(known) + 1)
        ]
