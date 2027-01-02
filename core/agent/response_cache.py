"""Cache rules for agent answers shared across sessions and query modes."""
import json
import logging
import re
from typing import TypeGuard

from core.agent.answers import is_usable_answer
from core.agent.constants import compaction_limits, has_osint_operators, mentions_local_documents
from core.agent.intents import is_memory_query, is_store_command
from core.agent.result_selection import SOURCE_FIELDS, result_url, valid_source_fields
from core.agent.search_query import CURRENT_TERMS
from core.agent.session import SessionManager
from core.agent.session_restore import MAX_RESTORED_RESULTS
from core.cache import CacheManager
from core.robustness import safe_execute
from tools.rag_search import EMBEDDING_ERROR, INDEX_ERROR, NO_DOCUMENTS
from tools.search_options import search_options

logger = logging.getLogger("crawllama")

# Wording that asks for the state of the world right now; such answers go stale
# long before the response cache expires.
_VOLATILE_QUERY_RE = re.compile(rf"\b(?:{CURRENT_TERMS}|gerade|jetzt|right now)\b")


def needs_live_answer(query: str) -> bool:
    """Memory commands, live operators and time-sensitive requests bypass caching."""
    lower = query.lower()
    return bool(
        mentions_local_documents(lower)
        or is_memory_query(query)
        or has_osint_operators(query)
        or is_store_command(query)
        or _VOLATILE_QUERY_RE.search(lower)
    )


def response_key(
    query: str, namespace: str | None, tool_assisted: bool, model: tuple[str, str],
    *, config: dict | None = None, review_settings: dict | None = None,
) -> str:
    """Scope cached answers to the running model, answer review and web search settings."""
    settings = None
    if tool_assisted:
        config = config or {}
        settings = {**search_options(config), **compaction_limits(config.get("search", {}))}
    return json.dumps(
        ["agent-response-v6", namespace, tool_assisted, model, review_settings, settings, query], sort_keys=True,
    )


def _copy_sources(rows: object) -> list[dict[str, str]] | None:
    """Copy only display fields. Dropping even one invalid row would shift citations."""
    if not isinstance(rows, list) or not 1 <= len(rows) <= MAX_RESTORED_RESULTS:
        return None
    sources = []
    for row in rows:
        if not valid_source_fields(row) or result_url(row) is None:
            return None
        sources.append({key: row.get(key, "") for key in SOURCE_FIELDS})
    return sources


def _cacheable_answer(answer: object) -> TypeGuard[str]:
    """Retry temporary index failures and empty lookups after an index update."""
    return is_usable_answer(answer) and answer.strip() not in (EMBEDDING_ERROR, INDEX_ERROR, NO_DOCUMENTS)


def cache_entry(answer: str, session: SessionManager, *, searched: bool) -> str | dict | None:
    """Only attach sources when this turn replaced the session's search results."""
    if not _cacheable_answer(answer):
        return None
    if not searched:
        return answer
    sources = _copy_sources(session.last_search_results)
    if sources is None:
        # A failed search cleared the results. Leave the next attempt free to retry.
        return None
    return {"answer": answer, "sources": sources, "search_query": session.last_search_query}


def restore_answer(entry: object, session: SessionManager) -> str | None:
    """Restore a complete cached search or leave the active session untouched."""
    if _cacheable_answer(entry):
        return entry
    if not isinstance(entry, dict):
        return None
    answer = entry.get("answer")
    query = entry.get("search_query")
    if not _cacheable_answer(answer) or not isinstance(query, str):
        return None
    sources = _copy_sources(entry.get("sources"))
    if sources is None:
        return None
    session.set_search_results(sources, query)
    return answer


def read_answer(cache: CacheManager, key: str, session: SessionManager) -> str | None:
    """Treat unavailable or malformed cache entries as misses."""
    success, entry = safe_execute(cache.get, key, default=None, log_error=False)
    return restore_answer(entry, session) if success else None


def write_answer(cache: CacheManager, key: str, answer: str, session: SessionManager, *, searched: bool) -> None:
    """Cache eligible answers without interrupting session persistence on failure."""
    entry = cache_entry(answer, session, searched=searched)
    if entry is not None:
        success, _ = safe_execute(cache.set, key, entry, log_error=False)
        if not success:
            logger.warning("Failed to cache response")
