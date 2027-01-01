"""Checks shared by initial and model-generated multi-hop web searches."""

from core.agent.constants import INJECTION_REFUSAL_MESSAGE
from core.agent.injection_guard import is_prompt_injection_attempt
from core.agent.intents import session_route
from core.agent.privacy_guard import is_private_person_lookup, privacy_refusal
from core.agent.result_formatting import format_search_results_with_links
from core.agent.result_selection import result_url
from core.agent.search_query import normalize_extracted_query
from core.robustness import normalize_query_text
from tools.search_ranking import NO_SEARCH_RESULTS


def web_search_refusal(query: str) -> tuple[str, str] | None:
    """Return a fixed reason and user-facing message before any external call."""
    if is_private_person_lookup(query):
        return "private-person lookup", privacy_refusal(query)
    if is_prompt_injection_attempt(query):
        return "prompt injection", INJECTION_REFUSAL_MESSAGE
    if session_route(query) is not None:
        return "session request", "This request needs the standard agent with access to your session."
    return None


def followup_query(reply: str, previous: list[str]) -> str | None:
    """Reject unusable terms and repetitions without changing search operators."""
    query = normalize_query_text(reply)
    normalized = normalize_extracted_query(query)
    key = normalized.casefold()
    if not key or any(normalize_extracted_query(old).casefold() == key for old in previous):
        return None
    if web_search_refusal(query) or (normalized != query and web_search_refusal(normalized)):
        return None
    return query


def numbered_evidence(hits: list[dict], sources: list[dict]) -> str | None:
    """Add new *hits* to *sources* and render all hits under their permanent numbers.

    Each search counts its results from 1. Without common numbers "[1]" could
    mean a page of any search, and the model made up numbers of its own.
    """
    numbers = {source["url"]: number for number, source in enumerate(sources, 1)}
    lines = {}
    for hit in hits:
        url = result_url(hit) if isinstance(hit, dict) else None
        if url is None:
            continue
        title, snippet = (str(hit.get(key) or "").strip() for key in ("title", "snippet"))
        if url not in numbers:
            sources.append({"url": url, "title": title or "No Title", "snippet": snippet})
            numbers[url] = len(sources)
        lines.setdefault(numbers[url], f"[{numbers[url]}] {title or 'No Title'}\n    URL: {url}\n    {snippet}")
    return "\n\n".join(lines.values()) or None


def search_evidence(result: object) -> str | None:
    """Only pass usable web results to the model, never a tool failure notice."""
    if isinstance(result, list):
        result = format_search_results_with_links(result)
    if not isinstance(result, str):
        return None
    text = result.strip()
    if not text or text == NO_SEARCH_RESULTS or text.startswith("Search failed:"):
        return None
    return text
