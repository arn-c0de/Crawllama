"""Validate saved agent state before replacing the active session."""

from collections import deque
from dataclasses import dataclass
from typing import Any, TypeGuard

from core.agent.result_selection import result_url, valid_source_fields
from utils.content_sanitizer import EXTERNAL_CONTENT_END, EXTERNAL_CONTENT_START
from utils.sanitize import sanitize_url_for_logging

MAX_RESTORED_RESULTS = 50
REDACTED_URL = "REDACTED"


def empty_last_content() -> dict[str, Any]:
    return {"type": None, "subject": None, "summary": None}


def page_matches_result(page: object, result: dict[str, Any] | None) -> TypeGuard[dict[str, Any]]:
    """Validate live and saved pages, allowing legacy entries without a URL."""
    if result is None or not isinstance(page, dict):
        return False
    content = page.get("content")
    if not isinstance(content, str) or not content.strip():
        return False
    if EXTERNAL_CONTENT_START in content or EXTERNAL_CONTENT_END in content:
        if not (content.startswith(EXTERNAL_CONTENT_START) and content.endswith(EXTERNAL_CONTENT_END)):
            return False
        body = content[len(EXTERNAL_CONTENT_START):-len(EXTERNAL_CONTENT_END)]
        if not body.strip() or EXTERNAL_CONTENT_START in body or EXTERNAL_CONTENT_END in body:
            return False
    if not all(isinstance(page.get(key, ""), str) for key in ("cached_at", "url", "title")):
        return False
    url = page.get("url", "")
    if url in ("", REDACTED_URL):
        return True
    source = result_url(result)
    return source is not None and url in (source, sanitize_url_for_logging(source))


def trim_page_cache(pages: dict[int, dict[str, Any]], limit: int) -> None:
    """Evict the oldest pages using the same policy for live and restored data."""
    def timestamp(number: int) -> str:
        page = pages[number]
        value = page.get("cached_at") if isinstance(page, dict) else None
        return value if isinstance(value, str) else ""

    excess = len(pages) - max(0, limit)
    if excess > 0:
        oldest = sorted(pages, key=timestamp)
        for key in oldest[:excess]:
            del pages[key]


def _history(rows: Any, limit: int) -> list[dict[str, Any]]:
    if not isinstance(rows, list) or limit <= 0:
        return []
    valid = (
        row for row in rows
        if isinstance(row, dict)
        and isinstance(row.get("query"), str)
        and isinstance(row.get("response"), str)
    )
    return list(deque(valid, maxlen=limit))


def _results_and_pages(
    rows: Any, pages: Any, limit: int
) -> tuple[list[dict[str, Any]], dict[int, dict[str, Any]]]:
    results: list[dict[str, Any]] = []
    cache: dict[int, dict[str, Any]] = {}
    if not isinstance(rows, list):
        return results, cache
    if not isinstance(pages, dict):
        pages = {}
    for number, result in enumerate(rows[:MAX_RESTORED_RESULTS], start=1):
        if not valid_source_fields(result):
            continue
        results.append(result)
        # Match the saved 1-based position first. Invalid rows removed above
        # must never cause a page to be attributed to a different source.
        page = pages.get(str(number))
        if page_matches_result(page, result):
            cache[len(results)] = page
    trim_page_cache(cache, limit)
    return results, cache


@dataclass
class RestoredSession:
    conversation_history: list[dict[str, Any]]
    last_search_results: list[dict[str, Any]]
    last_search_query: str
    loaded_pages_cache: dict[int, dict[str, Any]]
    last_content: dict[str, Any]
    last_full_response: str = ""  # Only in-memory snapshots keep the export text.


def restore_session(data: object, *, max_history: int, max_pages: int) -> RestoredSession:
    """Recover usable entries from untrusted JSON without changing live state."""
    if not isinstance(data, dict):
        raise ValueError("Session file is not a JSON object")

    fields = {"conversation_history", "last_search_results", "last_search_query", "loaded_pages_cache", "last_content"}
    if data and fields.isdisjoint(data):
        raise ValueError("Unrecognized session document")

    results, pages = _results_and_pages(
        data.get("last_search_results"), data.get("loaded_pages_cache"), max_pages
    )
    query = data.get("last_search_query")
    content = empty_last_content()
    saved = data.get("last_content")
    if isinstance(saved, dict):
        for key in content:
            if isinstance(saved.get(key), str):
                content[key] = saved[key]

    return RestoredSession(
        conversation_history=_history(data.get("conversation_history"), max_history),
        last_search_results=results,
        last_search_query=query if isinstance(query, str) else "",
        loaded_pages_cache=pages,
        last_content=content,
    )
