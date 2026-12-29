"""Cache rules for agent answers shared across sessions and query modes."""
import json
import re
from typing import TypeGuard

from core.agent.answers import is_usable_answer
from core.agent.constants import has_osint_operators, mentions_local_documents
from core.agent.intents import is_memory_query, is_store_command
from core.agent.search_query import CURRENT_TERMS
from core.agent.session import SessionManager
from core.agent.session_restore import MAX_RESTORED_RESULTS
from tools.rag_search import INDEX_ERROR, NO_DOCUMENTS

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


def response_key(query: str, namespace: str | None, tool_assisted: bool) -> str:
    """Encode every mode consistently so literal query prefixes cannot alias other keys."""
    # Older tool answers did not carry their numbered sources.
    prefix = "agent-response-v2" if tool_assisted else "agent-response"
    return json.dumps([prefix, namespace, tool_assisted, query])


def _copy_sources(rows: object) -> list[dict[str, str]] | None:
    """Copy only display fields. Dropping even one invalid row would shift citations."""
    if not isinstance(rows, list) or not 1 <= len(rows) <= MAX_RESTORED_RESULTS:
        return None
    sources = []
    for row in rows:
        if not isinstance(row, dict):
            return None
        source = {key: row.get(key, "") for key in ("url", "title", "snippet")}
        if not all(isinstance(value, str) for value in source.values()) or not source["url"].strip():
            return None
        sources.append(source)
    return sources


def _cacheable_answer(answer: object) -> TypeGuard[str]:
    """Retry temporary index failures and empty lookups after an index update."""
    return is_usable_answer(answer) and answer.strip() not in (INDEX_ERROR, NO_DOCUMENTS)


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
