"""Session state handling for SearchAgent."""
import logging
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any

from core.agent.session_restore import RestoredSession, empty_last_content, restore_session, trim_page_cache
from utils.private_files import FileRevision, file_revision, read_private_json, write_private_json

logger = logging.getLogger("crawllama")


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

    def refresh_if_changed(self) -> None:
        """Refresh under the caller's per-principal lock, preserving local-only state on hits."""
        revision = file_revision(self.session_file)
        if revision is None:
            if self._file_revision is not None:
                self.clear_state()
                self._file_revision = None
            return

        if revision != self._file_revision and not self.load():
            # Never answer from a stale snapshot or overwrite an unreadable update.
            raise OSError("Could not refresh the saved session")

    def record_history(self, query: str, response: str, context_limit: int) -> None:
        self.last_full_response = response
        if self.max_history > 0:
            self.conversation_history.append({
                "query": query,
                "response": response[:context_limit],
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
        self.last_search_results = results
        self.last_search_query = query
        self.loaded_pages_cache = {}

    def snapshot(self) -> RestoredSession:
        """Save the conversation and sources before a speculative answer."""
        return RestoredSession(
            conversation_history=[row.copy() for row in self.conversation_history],
            last_search_results=[row.copy() for row in self.last_search_results],
            last_search_query=self.last_search_query,
            loaded_pages_cache={key: page.copy() for key, page in self.loaded_pages_cache.items()},
            last_content=self.last_content.copy(),
            last_full_response=self.last_full_response,
        )

    def restore(self, state: RestoredSession) -> None:
        """Adopt the saved state without replacing the session's identity or limits."""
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
        self.conversation_history = []
        self.last_search_results = []
        self.last_search_query = ""
        self.loaded_pages_cache = {}
        self.last_content = empty_last_content()
        self.last_full_response = ""
        return stats

    def save(self) -> bool:
        try:
            session_data = {
                "timestamp": datetime.now().isoformat(),
                "conversation_history": self.conversation_history,
                "last_search_results": self.last_search_results,
                "last_search_query": self.last_search_query,
                "loaded_pages_cache": self.loaded_pages_cache,
                "last_content": self.last_content,
            }

            self._file_revision = write_private_json(self.session_file, session_data)
            logger.info(f"Session saved to {self.session_file}")
            return True

        except Exception as e:
            logger.error(f"Failed to save session: {e}")
            return False

    def load(self) -> bool:
        if not self.session_file.exists():
            logger.info("No previous session found")
            return False

        try:
            session_data, revision = read_private_json(self.session_file)
            restored = restore_session(
                session_data, max_history=self.max_history, max_pages=self.MAX_CACHED_PAGES
            )
            self.restore(restored)
            self._file_revision = revision

            logger.info(
                "Restored: %s conversation entries, %s search results",
                len(self.conversation_history),
                len(self.last_search_results),
            )

            return True

        except Exception as e:
            logger.error(f"Failed to load session: {e}")
            return False
