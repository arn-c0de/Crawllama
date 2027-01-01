"""Compact raw search hits and render numbered references for prompts and answers."""

from collections.abc import Iterable, Iterator, Sequence
from itertools import islice

from core.agent.constants import DEFAULT_MAX_SNIPPET_CHARS, DEFAULT_SESSION_MAX_RESULTS, compaction_limits
from core.agent.result_selection import result_url, validate_result_numbers
from core.agent.session import SessionManager
from tools.search_ranking import NO_SEARCH_RESULTS
from utils.patterns import unique_by_url
from utils.sanitize import redact_urls_in_text, sanitize_url_for_reference
from utils.text_cleaner import truncate_at_word

_MAX_TITLE_CHARS = 220
_CONTEXT_RESULT_LIMIT = 15
_CONTEXT_SNIPPET_CHARS = 150


def _numbered_results(results: Iterable[object], *, redact: bool = True) -> Iterator[tuple[int, dict[str, str]]]:
    """Keep session indices even if a damaged entry cannot be displayed."""
    for number, result in enumerate(results or (), 1):
        if not isinstance(result, dict):
            continue
        url = result_url(result)
        if url is None:
            continue
        title, snippet = result.get("title"), result.get("snippet")
        title = (title.strip() or "No Title") if isinstance(title, str) else "No Title"
        snippet = snippet.strip() if isinstance(snippet, str) else ""
        if redact:
            url = sanitize_url_for_reference(url)
        yield number, {
            "url": url,
            "title": redact_urls_in_text(title, for_sharing=True),
            "snippet": redact_urls_in_text(snippet, for_sharing=True),
        }


def compact_search_results(
    results: Iterable[object],
    max_results: int = DEFAULT_SESSION_MAX_RESULTS,
    max_snippet_chars: int = DEFAULT_MAX_SNIPPET_CHARS,
) -> list[dict[str, str]]:
    """Deduplicate raw hits before assigning their permanent session numbers."""
    if not results or max_results <= 0:
        return []

    hits = (result for _, result in _numbered_results(results, redact=False))
    compact = []
    for result in islice(unique_by_url(hits), max_results):
        result["title"] = result["title"][:_MAX_TITLE_CHARS]
        result["snippet"] = (
            truncate_at_word(result["snippet"], max_snippet_chars, rstrip=True)
            if max_snippet_chars > 0 else ""
        )
        compact.append(result)
    return compact


def store_search_results(
    session: SessionManager, results: Iterable[object], query: str, settings: dict,
) -> list[dict[str, str]]:
    """Replace even empty results so follow-ups never refer to a previous search."""
    limits = compaction_limits(settings)
    compact = compact_search_results(results, limits["session_max_results"], limits["max_snippet_chars"])
    session.set_search_results(compact, query)
    return compact[:max(1, limits["context_max_results"])]


def format_result_context(results: Iterable[object]) -> str:
    """Summarize the first session entries for follow-up questions."""
    lines = []
    for number, result in _numbered_results(islice(results or (), _CONTEXT_RESULT_LIMIT)):
        lines.append(f"[{number}] {result['title']}")
        lines.append(f"URL: {result['url']}")
        if result["snippet"]:
            lines.append(result["snippet"][:_CONTEXT_SNIPPET_CHARS])
    return "Available search results (references):\n" + "\n".join(lines) if lines else ""


def format_source_urls(results: Iterable[object]) -> str:
    """Build the source reference block appended to an answer."""
    lines = []
    for number, result in _numbered_results(results):
        lines.append(f"[{number}] {result['url']}")
        lines.append(f"    → {result['title']}\n")
    return "\n\n═══ Source Reference ═══\n\n" + "\n".join(lines) if lines else ""


def format_search_results_with_links(results: Iterable[object]) -> str:
    """Render the numbered search results for the current prompt."""
    lines = []
    for number, result in _numbered_results(results):
        snippet = truncate_at_word(result["snippet"], DEFAULT_MAX_SNIPPET_CHARS)
        lines.append(f"[{number}] {result['title']}")
        lines.append(f"    URL: {result['url']}")
        lines.append(f"    {snippet}\n")
    if not lines:
        return NO_SEARCH_RESULTS
    return "Search Results:\n\n" + "\n".join(lines)


def format_source_overview(results: Sequence[object], numbers: Sequence[int]) -> str:
    """List selected session sources without loading pages or calling a model."""
    selected, error = validate_result_numbers(numbers, len(results))
    if error:
        return error
    by_number = dict(_numbered_results(results))
    lines = []
    for number in selected:
        result = by_number.get(number)
        if result is None:
            return f"Error accessing result #{number}."
        lines.append(f"[{number}] {result['title']} - {result['url']}")
    return "\n".join(lines)
