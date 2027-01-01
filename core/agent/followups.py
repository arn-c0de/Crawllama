"""Conversation-dependent query detection without a running search agent."""
import re
from collections.abc import Collection, Mapping, Sequence

from core.agent.constants import NAME_PATTERN

# Pronouns and references that indicate a follow-up question
FOLLOWUP_PRONOUN_PATTERNS = [
    r'\bdiese[rs]?\b',  # dieser, diese, dieses
    r'\b(?:er|sie|es)\b',  # er, sie, es
    r'\bihm\b', r'\bihr\b', r'\bsein\b',  # ihm, ihr, sein
    r'\bdas\b',  # das (when at start)
    r'\bwelche[rs]?\b',  # welcher, welche, welches
    r'\b(?:darüber|davon|dazu)\b',
]

# These often refer to a word of the same sentence ("how maple trees produce
# their sap"), so they only count among the first words ("What is his job?").
_LEADING_PRONOUN_RE = re.compile(
    r"^\W*(?:\w+\W+){0,4}(?:seine[mnrs]?|ihre[mnrs]?|ihn(?:en)?"
    r"|he|she|him|his|hers?|they|them|theirs?|its?)\b"
)

# Keywords that mark a query as a fresh search rather than a follow-up
SEARCH_COMMAND_KEYWORDS = ["suche", "finde", "zeige", "search"]

# Capitalized words NAME_PATTERN matches that are not person names (default of
# the "context.name_blacklist" setting)
DEFAULT_NAME_BLACKLIST = (
    "User", "Assistant", "System", "Der", "Die", "Das", "Ein", "Eine", "Keine", "Alle"
)
# Follow-up detection: conversations scanned for names, and the word count up
# to which a query counts as a short follow-up
_NAME_HISTORY_ENTRIES = 3
_SHORT_QUERY_MAX_WORDS = 5


def recent_names(
    history: Sequence[Mapping[str, str]],
    blacklist: Collection[str] = DEFAULT_NAME_BLACKLIST,
) -> list[str]:
    """Collect distinct candidate names in order of appearance."""
    return list(dict.fromkeys(
        name
        for entry in history[-_NAME_HISTORY_ENTRIES:]
        for name in NAME_PATTERN.findall(entry.get("query", "") + " " + entry.get("response", ""))
        if name not in blacklist
    ))


def is_likely_followup(query: str) -> bool:
    """Recognize pronouns and short questions without inspecting history."""
    lower = query.lower()
    if _LEADING_PRONOUN_RE.match(lower) or any(re.search(pattern, lower) for pattern in FOLLOWUP_PRONOUN_PATTERNS):
        return True
    return len(query.split()) <= _SHORT_QUERY_MAX_WORDS and not any(
        kw in lower for kw in SEARCH_COMMAND_KEYWORDS
    )


def mentions_name(query: str, names: Collection[str]) -> bool:
    """Check for a reference to a name from a previous turn."""
    lower = query.lower()

    # A first name alone counts, including inflected forms such as "Peters".
    return any(len(part) > 2 and part.lower() in lower for name in names for part in name.split())
