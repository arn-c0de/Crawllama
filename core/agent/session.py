"""Session state handling for SearchAgent."""
import json
import logging
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any

from utils.private_files import private_file_writer

logger = logging.getLogger("crawllama")


@dataclass
class SessionManager:
    session_file: Path
    max_history: int = 20
    conversation_history: list[dict[str, Any]] = field(default_factory=list)
    last_search_results: list[dict[str, Any]] = field(default_factory=list)
    last_search_query: str = ""
    loaded_pages_cache: dict[int, dict[str, Any]] = field(default_factory=dict)
    last_content: dict[str, Any] = field(default_factory=lambda: {
        "type": None,
        "subject": None,
        "summary": None,
    })

    # Maximum loaded pages kept in cache (prevents unbounded context growth)
    MAX_CACHED_PAGES: int = 3
    cache_namespace: str | None = None

    def record_history(self, query: str, response: str, context_limit: int) -> None:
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
        limit = max(0, self.MAX_CACHED_PAGES)
        excess = len(self.loaded_pages_cache) - limit
        if excess > 0:
            oldest = sorted(self.loaded_pages_cache, key=lambda n: self.loaded_pages_cache[n].get("cached_at", ""))
            for key in oldest[:excess]:
                del self.loaded_pages_cache[key]

    def set_search_results(self, results: list[dict[str, Any]], query: str) -> None:
        """Store a new result list, dropping pages loaded for the previous one.

        ``loaded_pages_cache`` is keyed by result number: kept across searches,
        "Loaded page [2]" in the follow-up context was page 2 of the OLD list.
        """
        self.last_search_results = results
        self.last_search_query = query
        self.loaded_pages_cache = {}

    def clear_state(self) -> dict[str, int]:
        stats = {
            "conversation_entries": len(self.conversation_history),
            "search_results": len(self.last_search_results),
        }
        self.conversation_history = []
        self.last_search_results = []
        self.last_search_query = ""
        self.loaded_pages_cache = {}
        self.last_content = {
            "type": None,
            "subject": None,
            "summary": None,
        }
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

            # Write to a temp file and rename: a crash mid-write can no longer
            # truncate/corrupt the existing session file.
            with private_file_writer(self.session_file) as f:
                json.dump(session_data, f, indent=2, ensure_ascii=False)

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
            with open(self.session_file, encoding="utf-8") as f:
                session_data = json.load(f)

            if not isinstance(session_data, dict):
                logger.warning("Session file is not a JSON object; ignoring")
                return False

            # SECURITY: restored session content is untrusted (it can be tampered
            # with on disk and is later fed back into prompts). Enforce expected
            # types and cap list/dict sizes to prevent state poisoning and
            # context bloat.
            def _as_list(value, cap):
                return value[:cap] if isinstance(value, list) else []

            # Keep the NEWEST entries (record_history keeps the tail too) and
            # only well-formed ones: context building indexes entry['query'].
            history = session_data.get("conversation_history")
            history = [
                entry for entry in (history if isinstance(history, list) else [])
                if isinstance(entry, dict)
                and isinstance(entry.get("query"), str)
                and isinstance(entry.get("response"), str)
            ]
            self.conversation_history = history[-self.max_history:] if self.max_history > 0 else []
            # Match pages to their original result before compacting invalid rows.
            results = _as_list(session_data.get("last_search_results"), 50)
            pages = session_data.get("loaded_pages_cache")
            self.last_search_results = []
            self.loaded_pages_cache = {}
            for number, result in enumerate(results, start=1):
                if not isinstance(result, dict) or any(
                    field in result and not isinstance(result[field], str)
                    for field in ("title", "url", "snippet")
                ):
                    continue
                self.last_search_results.append(result)
                page = pages.get(str(number)) if isinstance(pages, dict) else None
                if isinstance(page, dict) and all(
                    isinstance(page.get(field, ""), str)
                    for field in ("cached_at", "url", "title", "content")
                ):
                    self.loaded_pages_cache[len(self.last_search_results)] = page
            self._trim_page_cache()
            last_query = session_data.get("last_search_query", "")
            self.last_search_query = last_query if isinstance(last_query, str) else ""

            last_content = session_data.get("last_content")
            default_content = {"type": None, "subject": None, "summary": None}
            self.last_content = last_content if isinstance(last_content, dict) else default_content

            logger.info(
                "Restored: %s conversation entries, %s search results",
                len(self.conversation_history),
                len(self.last_search_results),
            )

            return True

        except Exception as e:
            logger.error(f"Failed to load session: {e}")
            return False
