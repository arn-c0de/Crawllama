"""Build context for explicit references using only saved search data."""

from core.agent.constants import DEFAULT_MAX_SNIPPET_CHARS, extract_result_numbers
from core.agent.result_selection import get_result, result_url, validate_result_numbers
from core.agent.session import SessionManager
from core.agent.session_restore import page_matches_result
from utils.content_sanitizer import EXTERNAL_CONTENT_END, EXTERNAL_CONTENT_START, filter_prompt_injection
from utils.sanitize import sanitize_url_for_logging

_MAX_CONTEXT_CHARS = 12_000


def _excerpt(value: object, limit: int) -> str:
    """Bound untrusted text both before filtering and after decoding."""
    if not isinstance(value, str):
        return ""
    return filter_prompt_injection(value[:limit]).strip()[:limit]


def selected_source_context(session: SessionManager, query: str) -> tuple[str, str | None]:
    """Return all requested source summaries first, then matching page excerpts."""
    results = session.last_search_results
    numbers, error = validate_result_numbers(extract_result_numbers(query), len(results))
    if error:
        return "", error

    # Reserve room for every selected source, even if a single page is huge.
    budget = _MAX_CONTEXT_CHARS - len(EXTERNAL_CONTENT_START) - len(EXTERNAL_CONTENT_END) - 2
    # Each source gets six shares. Title and snippet take one each, URL two,
    # leaving two for labels, separators and cached page text.
    field_limit = min(DEFAULT_MAX_SNIPPET_CHARS, budget // (6 * len(numbers)))
    summaries = []
    pages = []
    for number in numbers:
        result = get_result(results, number)
        if result is None or not (url := result_url(result)):
            return "", f"Error accessing result #{number}."
        title = _excerpt(result.get("title"), field_limit) or "No Title"
        snippet = _excerpt(result.get("snippet"), field_limit)
        address = _excerpt(sanitize_url_for_logging(url), field_limit * 2)
        summary = f"[{number}] {title}\nURL: {address}"
        if snippet:
            summary += f"\n{snippet}"
        summaries.append(summary)

        page = session.loaded_pages_cache.get(number)
        if page_matches_result(page, result):
            body = page["content"].removeprefix(EXTERNAL_CONTENT_START).removesuffix(EXTERNAL_CONTENT_END)
            pages.append((number, body))

    content = "\n\n".join(summaries)
    if pages:
        page_limit = (budget - len(content)) // len(pages)
        for number, body in pages:
            label = f"\n\nLoaded page [{number}]:\n"
            if page_limit > len(label):
                content += label + _excerpt(body, page_limit - len(label))
    return f"{EXTERNAL_CONTENT_START}\n{content}\n{EXTERNAL_CONTENT_END}", None
