"""Query-intent detection shared by the agent and its tools flow.

NOTE: The German keywords/patterns below are intentional - the agent PARSES
German user queries and they must stay in German even though all output
strings are in English.
"""
import re
from enum import StrEnum

from core.agent.constants import URL_PATTERN, is_result_reference, mentions_local_documents, source_question
from core.agent.memory_forget import unsupported_forget_notice
from core.robustness import normalize_query_text

# Keywords that trigger automatic intel extraction ("merke dir diese email").
# Matched as whole words: as substrings "merke" hit "Merkel"/"bemerkenswert".
INTEL_STORE_KEYWORDS = ['merken', 'merke', 'merk', 'speichern', 'speichere', 'speicher', 'remember', 'store']

# A store command, not a question about the memory store: the keyword opens
# the request ("merke dir ...", "please store ..."), or a German request ends
# in the infinitive ("kannst du dir das merken?", "..., dass du dir X merkst").
# The gap may cross a dot inside a word ("max@firma.de", "www.x.de") but not a
# sentence end.
_STORE_GAP = r"(?:[^?!.]|\.(?=\w)){0,80}?"
_INTEL_STORE_RE = re.compile(
    r"^\s*(?:(?:can|could|would) you\s+|(?:kannst|könntest) du\s+)?(?:please\s+|bitte\s+)?(?:"
    + "|".join(INTEL_STORE_KEYWORDS) + r")\b"
    r"|^\s*(?:kannst|könntest|würdest)\s+du\s+(?:dir\s+)?" + _STORE_GAP + r"\b(?:merken|speichern)\b"
    r"|\bdass\s+du\s+dir\b" + _STORE_GAP + r"\bmerkst\b"
)


# An explicit request to read the assistant's memory, anchored at the start.
# Gaps between words are bounded ([^?!.]{0,60}) to keep matching linear-ish.
_GAP = r"[^?!.]{0,60}?"
_MEMORY_NOUN = r"(?:memory(?:[ -]?store)?|gedächtnis)"
_MEMORY_QUERY_RE = re.compile(
    r"^\s*(?:"
    # what's / what is / what are (stored) in (the|your) memory (store)
    rf"what(?:'s|’s|\s+is|\s+are)?\s+(?:stored\s+)?in\s+(?:the\s+|your\s+)?{_MEMORY_NOUN}"
    # what/which ... do/did/have you remember/store/save/memorize
    rf"|(?:what|which\b{_GAP})\s+(?:do|did|have)\s+you\s+(?:remember|stored?|memorized?|saved?)"
    r"|do\s+you\s+remember|have\s+you\s+(?:stored|saved|memorized)"
    rf"|(?:show|list|display)\s+(?:me\s+)?(?:your\s+{_MEMORY_NOUN}|(?:the\s+)?{_MEMORY_NOUN}"
    r"|what\s+you\s+(?:remember|stored|saved))"
    # German: was/welche ... hast du ... gemerkt/gespeichert
    rf"|(?:was|welche\b{_GAP})\s+(?:hast\s+du|habt\s+ihr)\b{_GAP}\b(?:gemerkt|gespeichert)"
    rf"|was\s+(?:ist|steht)\s+(?:im|in\s+deinem)\s+{_MEMORY_NOUN}"
    rf"|(?:zeig|zeige|liste|list)\s+(?:mir\s+)?(?:den\s+|das\s+|dein(?:en)?\s+)?{_MEMORY_NOUN}"
    r"|was\s+merkst\s+du\s+dir|merkst\s+du\s+dir|woran\s+erinnerst\s+du\s+dich|erinnerst\s+du"
    r")\b",
    re.IGNORECASE,
)
# What may follow the memory phrase: nothing, an "about ..." topic, or
# filler. Anything else is an ordinary question that merely starts like a
# memory request ("show memory usage of chrome", "do you remember who won
# the 1990 World Cup?"). Keep whitespace inside each optional phrase so a
# failed match cannot redistribute a long run of spaces between phrases.
_MEMORY_QUERY_TAIL_RE = re.compile(
    r"\s*(?:(?:about|über|ueber|zu|von)\b.*"
    r"|(?:(?:dich|you)\s*)?(?:(?:so\s+far|bisher|already|schon)\s*)?"
    r"(?:(?:please|bitte)\s*)?(?:[?!.]+\s*)?)",
    re.IGNORECASE | re.DOTALL,
)


def is_memory_query(query: str) -> bool:
    """True for an explicit request to read assistant memory."""
    query = query.lower()
    if URL_PATTERN.search(query) or mentions_local_documents(query):
        return False
    match = _MEMORY_QUERY_RE.search(query)
    return match is not None and bool(_MEMORY_QUERY_TAIL_RE.fullmatch(query, match.end()))


def is_store_command(query: str) -> bool:
    """Whether this query requests a memory write."""
    return bool(_INTEL_STORE_RE.search(query.lower()))


class SessionRoute(StrEnum):
    CONTEXT = "context"
    RESULT = "result_reference"
    MEMORY = "memory"
    DOCUMENTS = "local_documents"

    @property
    def use_tools(self) -> bool:
        return self in (SessionRoute.RESULT, SessionRoute.DOCUMENTS)


def session_route(query: str) -> SessionRoute | None:
    """Requests that require the current SearchAgent session, even in multi-hop mode."""
    query = normalize_query_text(query)
    if query.startswith("<"):
        return SessionRoute.CONTEXT
    # The chosen sources decide, whatever words the question contains.
    if source_question(query):
        return SessionRoute.RESULT
    if unsupported_forget_notice(query):
        return SessionRoute.MEMORY
    if mentions_local_documents(query.lower()):
        return SessionRoute.DOCUMENTS
    if is_result_reference(query):
        return SessionRoute.RESULT
    if is_memory_query(query) or is_store_command(query):
        return SessionRoute.MEMORY
    return None
