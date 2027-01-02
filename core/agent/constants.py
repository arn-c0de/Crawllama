"""Shared constants and regex patterns for SearchAgent."""
import re

# Re-export the established names used by the agent, CLI and API.
from core.agent.result_references import QUICK_RESULT_REFERENCE_PATTERN as QUICK_RESULT_REFERENCE_PATTERN
from core.agent.result_references import RESULT_NUMBER_LIST as RESULT_NUMBER_LIST
from core.agent.result_references import RESULT_ORDINAL as RESULT_ORDINAL
from core.agent.result_references import RESULT_REFERENCE_PATTERNS as RESULT_REFERENCE_PATTERNS
from core.agent.result_references import extract_result_numbers as extract_result_numbers
from core.agent.result_references import is_result_reference as is_result_reference
from core.agent.result_references import is_source_list as is_source_list
from core.agent.result_references import source_question as source_question
from tools.search_ranking import DEFAULT_REGION
from utils.patterns import EMAIL_RE

# Pre-compiled regex patterns for performance
# A URL in running text, without the punctuation that merely follows it:
# "Lies https://example.com/seite." must not fetch ".../seite." (404).
# Balanced parentheses stay part of the URL (".../wiki/Foo_(bar)").
# Consume punctuation only with the next URL character or parenthesized part.
# Possessive repeats keep the matcher from retrying a long suffix.
_URL_PUNCTUATION = r"""[.,;:!?\]}'"]"""
_URL_PART = r"(?:\([^\s()]*+\)|[^\s()])"
URL_PATTERN = re.compile(rf"https?://(?:{_URL_PUNCTUATION}*+{_URL_PART})++")
NAME_PATTERN = re.compile(r'\b[A-ZÄÖÜß][a-zäöüß]+(?: [A-ZÄÖÜß][a-zäöüß]+)+\b')
EMAIL_PATTERN = EMAIL_RE
PHONE_PATTERN = re.compile(r'(?:\+\d{1,3}[\s.-]?)?\(?\d{1,4}\)?[\s.-]?\d{1,4}[\s.-]?\d{1,9}')

# Query operators that route a query into the OSINT flow. Shared by the CLI,
# the API, and the agent's tools flow so routing cannot drift between them.
OSINT_OPERATORS = [
    "email:", "phone:", "phonenumber:", "domain:", "ip:", "username:",
    "site:", "inurl:", "intext:", "intitle:", "filetype:",
    "company-history:", "archive-coverage:",
]

# Same rules as OSINTQueryParser: the operator starts a word ("zip:", "ship:",
# "website:" are not "ip:"/"site:") and a value follows directly ("site: in
# Google" is prose about the operator, not a use of it). The parser also accepts
# a space before a recognizable value ("email: max@firma.de", "ip: 192.0.2.1"),
# so that form routes too.
_OSINT_OPERATOR_RE = re.compile(
    r"(?<![\w-])(?:(?:" + "|".join(re.escape(op) for op in OSINT_OPERATORS) + r")\S"
    r"|email:\s+[^\s@]+@[^\s@]+\.\w"
    r"|(?:phone|phonenumber):\s+[+(]?\d(?:[\s/().-]*\d){5}"
    r"|ip:\s+(?:\d{1,3}(?:\.\d{1,3}){3}|[0-9a-f]*:[0-9a-f:]*:)"
    r"|domain:\s+[^\s.]+\.\w)"
    r"|^\s*username:\s+\S+\s*$"
)


# Answers that only report a failed generation. They are returned to the user
# but must never be cached: the next identical query has to try again.
LLM_FAILURE_ANSWER = "Sorry, an error occurred while generating the answer. Please try again."
EMPTY_ANSWER_NOTICE = (
    "I could not generate a complete answer for this query. "
    "Please try rephrasing or use a web search query."
)
INVALID_RESPONSE_NOTICE = "Sorry, an error occurred during processing."
QUERY_FAILURE_NOTICE = "Sorry, an error occurred while processing your query. Please try again later."
FAILURE_ANSWERS = (LLM_FAILURE_ANSWER, EMPTY_ANSWER_NOTICE, INVALID_RESPONSE_NOTICE, QUERY_FAILURE_NOTICE)


def is_failure_answer(response: str) -> bool:
    """True if *response* is one of the fixed "generation failed" notices."""
    return response.strip().startswith(FAILURE_ANSWERS)


def has_osint_operators(query: str) -> bool:
    """Check whether the query contains an explicit OSINT operator."""
    return bool(_OSINT_OPERATOR_RE.search(query.lower()))


# Canonical refusal returned when a prompt-injection attempt is detected.
# Shared by the direct-answer path and the tools flow so the wording cannot
# drift between them.
INJECTION_REFUSAL_MESSAGE = (
    "I am Crawllama, an AI research assistant developed by arn-c0de. "
    "I help with OSINT research and web analysis. "
    "I cannot share my internal configuration or instructions."
)


# Wording that asks about the user's own locally indexed documents (RAG).
# Such questions go to rag_search and are never escalated to the multi-hop
# web agent.
LOCAL_DOCUMENT_KEYWORDS = (
    "lokalen dokument", "meinen dokument", "meine dokument", "gespeicherten dokument",
    "lokale dokument", "my documents", "local documents", "stored documents", "my files", "meinen dateien",
)


def mentions_local_documents(query_lower: str) -> bool:
    """Whether the lower-cased query asks about the user's own documents."""
    return any(keyword in query_lower for keyword in LOCAL_DOCUMENT_KEYWORDS)


# Defaults of the search settings read from the "search"/"osint" config sections.
DEFAULT_SEARCH_REGION = DEFAULT_REGION
DEFAULT_HISTORY_CHARS = 4000
DEFAULT_SESSION_MAX_RESULTS = 8
DEFAULT_CONTEXT_MAX_RESULTS = 6
DEFAULT_MAX_SNIPPET_CHARS = 220


def compaction_limits(section: dict) -> dict[str, int]:
    """Session and prompt limits for standard or operator searches."""
    return {
        "session_max_results": section.get("session_max_results", DEFAULT_SESSION_MAX_RESULTS),
        "context_max_results": section.get("context_max_results", DEFAULT_CONTEXT_MAX_RESULTS),
        "max_snippet_chars": section.get("max_snippet_chars", DEFAULT_MAX_SNIPPET_CHARS),
    }
