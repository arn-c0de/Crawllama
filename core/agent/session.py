"""Session state handling for SearchAgent."""
import logging
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from copy import deepcopy
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any, Protocol

from filelock import FileLock, Timeout

from core import live_sources
from core.agent.session_restore import RestoredSession, empty_last_content, restore_session, trim_page_cache
from core.llm_protocol import LLMClient
from utils.private_files import (
    FileRevision,
    RevisionConflict,
    read_private_json,
    regular_file_revision,
    write_private_json,
)
from utils.sanitize import redact_urls_in_text

logger = logging.getLogger("crawllama")


class AgentHost(Protocol):
    """What a flow or mixin needs from the agent it is attached to (``self.agent``)."""

    config: dict[str, Any]
    llm: LLMClient
    session: "SessionManager"


@dataclass
class SessionManager:
    session_file: Path
    max_history: int = 20
    conversation_history: list[dict[str, Any]] = field(default_factory=list)
    last_search_results: list[dict[str, Any]] = field(default_factory=list)
    last_search_query: str = ""
    loaded_pages_cache: dict[int, dict[str, Any]] = field(default_factory=dict)
    last_content: dict[str, Any] = field(default_factory=empty_last_content)
    # The latest answer in full. The history keeps only a context-sized
    # excerpt, which is not enough for /export-report.
    last_full_response: str = ""

    # Maximum loaded pages kept in cache (prevents unbounded context growth)
    MAX_CACHED_PAGES: int = 3
    cache_namespace: str | None = None
    _file_revision: FileRevision | None = field(default=None, init=False, repr=False, compare=False)

    save_conflict: bool = field(default=False, init=False, repr=False, compare=False)

    @contextmanager
    def _edit(self, *, clearing: bool = False) -> Iterator[Path]:
        """Serialize cooperating writers across processes, even through renames."""
        target = self.session_file.absolute()
        lock = FileLock(f"{target}.lock", timeout=5)
        try:
            lock.acquire()
        except Timeout as exc:
            raise RevisionConflict("Session is busy") from exc
        try:
            revision = regular_file_revision(target)
            if revision != self._file_revision and not (clearing and revision is None):
                raise RevisionConflict("Session changed on disk")
            yield target
        finally:
            lock.release()

    def refresh_if_changed(self) -> None:
        """Refresh under the caller's per-principal lock, preserving local-only state on hits."""
        revision = regular_file_revision(self.session_file)
        if revision is None:
            if self._file_revision is not None:
                self.clear_state()
                self.save_conflict = False
                self._file_revision = None
            return

        if revision != self._file_revision and not self.load():
            # Never answer from a stale snapshot or overwrite an unreadable update.
            raise RevisionConflict("Could not refresh the saved session")

    def inherit_export_text(self, previous: "SessionManager") -> None:
        """Keep the unsaved full answer only for the same restored conversation."""
        if (
            previous.last_full_response
            and self._file_revision is not None
            and self._file_revision == previous._file_revision
            and self.cache_namespace == previous.cache_namespace
            and self.session_file.resolve() == previous.session_file.resolve()
            and self.conversation_history == previous.conversation_history
        ):
            self.last_full_response = previous.last_full_response

    def record_history(self, query: str, response: str, context_limit: int) -> None:
        response = redact_urls_in_text(response, for_sharing=True)
        self.last_full_response = response
        if self.max_history > 0:
            self.conversation_history.append({
                "query": redact_urls_in_text(query, for_sharing=True),
                "response": response[:max(0, context_limit)],
            })
            del self.conversation_history[:-self.max_history]
        else:
            self.conversation_history.clear()

        self._trim_page_cache()

    def _trim_page_cache(self) -> None:
        trim_page_cache(self.loaded_pages_cache, self.MAX_CACHED_PAGES)

    def set_search_results(self, results: list[dict[str, Any]], query: str) -> None:
        """Store a new result list, dropping pages loaded for the previous one.

        ``loaded_pages_cache`` is keyed by result number: kept across searches,
        "Loaded page [2]" in the follow-up context was page 2 of the OLD list.
        """
        live_sources.report(results)
        self.last_search_results = results
        self.last_search_query = redact_urls_in_text(query, for_sharing=True)
        self.loaded_pages_cache = {}

    def snapshot(self) -> RestoredSession:
        """Save the conversation and sources before a speculative answer."""
        state = RestoredSession(
            conversation_history=self.conversation_history,
            last_search_results=self.last_search_results,
            last_search_query=self.last_search_query,
            loaded_pages_cache=self.loaded_pages_cache,
            last_content=self.last_content,
            last_full_response=self.last_full_response,
        )
        return deepcopy(state)

    def restore(self, state: RestoredSession) -> None:
        """Restore a checkpoint without sharing mutable metadata with it."""
        self._adopt(deepcopy(state))

    def _adopt(self, state: RestoredSession) -> None:
        """Take ownership of an independent state, preserving history references."""
        self.conversation_history[:] = state.conversation_history
        self.last_search_results = state.last_search_results
        self.last_search_query = state.last_search_query
        self.loaded_pages_cache = state.loaded_pages_cache
        self.last_content = state.last_content
        self.last_full_response = state.last_full_response

    def clear_state(self) -> dict[str, int]:
        stats = {
            "conversation_entries": len(self.conversation_history),
            "search_results": len(self.last_search_results),
        }
        self.conversation_history.clear()
        self.last_search_results = []
        self.last_search_query = ""
        self.loaded_pages_cache = {}
        self.last_content = empty_last_content()
        self.last_full_response = ""
        return stats

    def clear(self, clear_memory: Callable[[], int] | None = None) -> dict[str, int]:
        """Refuse stale deletion before touching memory, conversation or cache."""
        with self._edit(clearing=True) as target:
            removed = clear_memory() if clear_memory is not None else 0
            current = regular_file_revision(target)
            if current is not None and current != self._file_revision:
                raise RevisionConflict("Session replaced during clear")
            target.unlink(missing_ok=True)
            self._file_revision = None
            self.save_conflict = False
            stats = self.clear_state()
            return {**stats, "memory_entries": removed, "cache_files": 0}

    def save(self) -> bool:
        self.save_conflict = False
        try:
            session_data = {
                "timestamp": datetime.now().isoformat(),
                "conversation_history": self.conversation_history,
                "last_search_results": self.last_search_results,
                "last_search_query": self.last_search_query,
                "loaded_pages_cache": self.loaded_pages_cache,
                "last_content": self.last_content,
            }

            with self._edit() as target:
                self._file_revision = write_private_json(
                    target, session_data, expected=self._file_revision
                )
            return True
        except RevisionConflict:
            self.save_conflict = True
            logger.warning("Session changed or is busy. Refusing stale save.")
            return False
        except (OSError, ValueError, TypeError, RecursionError) as exc:
            logger.error("Session save failed (%s)", type(exc).__name__)
            return False

    def load(self) -> bool:
        try:
            if regular_file_revision(self.session_file) is None:
                raise FileNotFoundError
            session_data, revision = read_private_json(self.session_file, strict=True)
            restored = restore_session(
                session_data, max_history=self.max_history, max_pages=self.MAX_CACHED_PAGES
            )
            if regular_file_revision(self.session_file) != revision:
                raise RevisionConflict("Session replaced while loading")
            self._adopt(restored)
            self.save_conflict = False
            self._file_revision = revision

            logger.info(
                "Restored: %s conversation entries, %s search results",
                len(self.conversation_history),
                len(self.last_search_results),
            )

            return True

        except FileNotFoundError:
            logger.info("No previous session found")
            return False
        except (OSError, ValueError, TypeError, RecursionError) as exc:
            logger.error("Session load failed (%s)", type(exc).__name__)
            return False
