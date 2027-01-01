"""Search intent and term extraction without agent or model dependencies."""

import re
from datetime import date

CURRENT_TERMS = (
    r"aktuell\w*|neueste\w*|heute|derzeit|momentan|latest|current(?:ly)?|today|news|"
    r"nachrichten|this week|diese woche"
)
CURRENT_INFO = re.compile(
    rf"\b({CURRENT_TERMS}|20[2-9]\d|"
    # An age changes every year and is rarely in the previous answer: the
    # follow-up "Wie alt ist er?" was answered "not stated" without a search.
    r"wie alt|how old)\b"
)
_WEB_SEARCH_PHRASES = (
    "suche im internet", "suche nach", "search for", "google",
    "web search", "websearch", "web-search", "find online", "search online",
    "look up online", "internet search", "web suche", "online suchen",
    "search the internet", "search in internet", "search in the internet",
    "search on the internet", "search the web", "search on the web", "websuche", "internetsuche",
)
# Whole words: "versuche" and "besuche" are no search, "Webseite" and "Bingen" no web context
_WEB_SEARCH_PHRASE_RE = re.compile(rf"\b(?:{'|'.join(map(re.escape, _WEB_SEARCH_PHRASES))}|googel\w*)\b")
_SEARCH_INTENT_RE = re.compile(r"\b(?:search|suchen?|such|find|finden?|look ?up)\b")
_WEB_CONTEXT_RE = re.compile(r"\b(?:internet|web|online|duckduckgo|bing)\b")
_SEARCH_INTENT_PATTERNS = (
    re.compile(r"(?i)^\s*(?:suche(?:\s+im\s+internet|\s+online)?\s+nach)\s+(.+)$"),
    re.compile(r"(?i)^\s*(?:search\s+for|find\s+information\s+about|look\s+up)\s+(.+)$"),
    # Not a bare "google": "Google CEO" and "Google Maps API" are about the company
    re.compile(r"(?i)^\s*google\s+(?:for|nach|(?:doch\s+|bitte\s+)?mal(?:\s+nach)?|bitte(?:\s+nach)?)\s+(.+)$"),
)
# Says where to search, not what for
_SEARCH_PLACE_RE = re.compile(r"(?i)\s+(?:im\s+(?:internet|web|netz)|(?:on|in)\s+the\s+(?:internet|web))[\s.?!]*$")
# Echoes of the extraction prompt: the LLM answered with no usable term.
_FAILED_EXTRACTION_MARKERS = (
    "search term",
    "return only",
    "actual search term",
    "how can i help",
)


def is_explicit_web_search_intent(query: str) -> bool:
    """Detect explicit intent to search the web/internet."""
    query_lower = query.lower()

    if _WEB_SEARCH_PHRASE_RE.search(query_lower):
        return True

    return bool(_SEARCH_INTENT_RE.search(query_lower) and _WEB_CONTEXT_RE.search(query_lower))


def normalize_extracted_query(value: str | None) -> str:
    """Remove conversational noise and discard echoes of the extraction prompt."""
    query = " ".join((value or "").split())
    query = query.lstrip(" \"'").rstrip(" \"'.,;:!?…")
    lowered = query.lower()
    if any(marker in lowered for marker in _FAILED_EXTRACTION_MARKERS):
        return ""
    return query


def extract_explicit_search_query(user_query: str) -> str:
    """Extract search phrase for common explicit search intents without LLM."""
    query = (user_query or "").strip()
    if not query:
        return ""

    for pattern in _SEARCH_INTENT_PATTERNS:
        match = pattern.match(query)
        if match:
            return normalize_extracted_query(_SEARCH_PLACE_RE.sub("", match.group(1)))

    return ""


def with_current_year(search_query: str, user_query: str) -> str:
    """Add the current year to searches for current information ("neueste Python-Version").

    Without it the search engines rank years-old pages ("latest version is
    3.12", 2024) first and the answer goes stale.
    """
    if CURRENT_INFO.search(user_query.lower()) and not re.search(r"\b(?:19|20)\d{2}\b", search_query):
        return f"{search_query} {date.today().year}"
    return search_query
