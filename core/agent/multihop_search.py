"""Checks shared by initial and model-generated multi-hop web searches."""

from core.agent.constants import INJECTION_REFUSAL_MESSAGE
from core.agent.injection_guard import is_prompt_injection_attempt
from core.agent.intents import session_route
from core.agent.privacy_guard import is_private_person_lookup, privacy_refusal
from core.agent.result_formatting import format_search_results_with_links
from core.agent.result_selection import result_url
from core.agent.search_query import normalize_extracted_query, previous_turn_hint
from core.robustness import normalize_query_text
from tools.search_ranking import NO_SEARCH_RESULTS
from utils.sanitize import redact_urls_in_text


def web_search_refusal(query: str) -> tuple[str, str] | None:
    """Return a fixed reason and user-facing message before any external call."""
    if is_private_person_lookup(query):
        return "private-person lookup", privacy_refusal(query)
    if is_prompt_injection_attempt(query):
        return "prompt injection", INJECTION_REFUSAL_MESSAGE
    if session_route(query) is not None:
        return "session request", "This request needs the standard agent with access to your session."
    return None


# A rewritten question only replaces a few words; anything much longer is an answer
_MAX_ADDED_CHARS = 200
# Start of the previous question and of its answer; together below _MAX_ADDED_CHARS
_TOPIC_CHARS = 95


def standalone_prompt(query: str, previous_turn: dict) -> str:
    """Ask for *query* with its references to the previous turn filled in."""
    return f"""Rewrite this question so that it can be understood without the conversation: "{query}"
{previous_turn_hint([previous_turn])}
Rules:
- Replace words that refer to the previous turn (he, she, it, er, sie, seine, davon, ...) with what they stand for.
- Keep the language, the meaning and every other word. Do not answer the question.
- If the question can already be understood on its own, return it unchanged.

Return ONLY the question, nothing else."""


def is_same_question(first: str, second: object) -> bool:
    """Compare two questions, ignoring case, quotes and end punctuation."""
    return normalize_extracted_query(first).casefold() == normalize_extracted_query(str(second or "")).casefold()


def _turn_start(previous_turn: dict) -> tuple[str, str]:
    question, answer = (
        " ".join(str(previous_turn.get(key) or "").split())[:_TOPIC_CHARS] for key in ("query", "response")
    )
    return question, answer


def question_with_topic(query: str, previous_turn: dict) -> str:
    """Without a rewrite, at least add the question and answer that *query* refers to.

    The answer matters: given the question alone, an outdated page decided who "he" is.
    """
    topic = " ".join(_turn_start(previous_turn)).strip()
    return f"{query} ({topic})" if topic else query


def question_with_context(query: str, previous_turn: dict) -> str:
    """*query* for an answer prompt, with the previous turn on labelled lines.

    With the turn in parentheses, llama3.1 refused to talk about a chancellor.
    """
    question, answer = _turn_start(previous_turn)
    return f"{query}\n\nPrevious question: {question}\nPrevious answer: {answer}"


def standalone_question(reply: str, query: str) -> str:
    """The rewritten question, or *query* if the reply is unusable.

    A name from the conversation can turn a harmless question into a
    private-person lookup. That one is returned, so the caller refuses it.
    """
    question = normalize_query_text(reply).strip(" \"'")
    if not normalize_extracted_query(question) or len(question) > len(query) + _MAX_ADDED_CHARS:
        return query
    if not is_private_person_lookup(question) and web_search_refusal(question):
        return query
    return question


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
    lines: dict[int, str] = {}
    for hit in hits:
        url = result_url(hit) if isinstance(hit, dict) else None
        if url is None:
            continue
        title, snippet = (str(hit.get(key) or "").strip() for key in ("title", "snippet"))
        if url not in numbers:
            sources.append({"url": url, "title": title or "No Title", "snippet": snippet})
            numbers[url] = len(sources)
        text = f"[{numbers[url]}] {title or 'No Title'}\n    URL: {url}\n    {snippet}"
        lines.setdefault(numbers[url], redact_urls_in_text(text, for_sharing=True))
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
