"""Shared constants and regex patterns for SearchAgent."""
import re

from utils.patterns import EMAIL_RE

# Pre-compiled regex patterns for performance
URL_PATTERN = re.compile(r'https?://[^\s]+')
NAME_PATTERN = re.compile(r'\b[A-ZÄÖÜß][a-zäöüß]+(?: [A-ZÄÖÜß][a-zäöüß]+)+\b')
EMAIL_PATTERN = EMAIL_RE
PHONE_PATTERN = re.compile(r'(?:\+\d{1,3}[\s.-]?)?\(?\d{1,4}\)?[\s.-]?\d{1,4}[\s.-]?\d{1,9}')

# Result reference patterns. A result number has one or two digits: "results
# 2024" / "Ergebnisse 2025" are election results of a year, not result #2024.
_RESULT_WORD = r'(?:results?|sources?|ergebnis(?:se)?|quellen?)'
# A number followed by a unit ("results 10 years ago", "ergebnisse 5 tage")
# is a quantity, not a result reference.
_RESULT_NUM_UNIT = (
    r'(?:years?|yrs?|days?|months?|weeks?|hours?|minutes?|seconds?|percent'
    r'|jahre?n?|tage?n?|monate?n?|wochen?|stunden?|minuten?|sekunden?|prozent)\b|%'
)
_RESULT_NUM = rf'\d{{1,2}}(?!\d)(?!\s*(?:{_RESULT_NUM_UNIT}))'

# Allow compact references such as "quelle2", but keep filenames and
# identifiers such as "results2.csv" and "source2sdk" in the normal query flow.
_LIST_NUMBER = rf'{_RESULT_NUM}(?!\w|\.\w)'
_RESULT_PREFIX = rf'\b{_RESULT_WORD}\s*:?\s*'
RESULT_ORDINAL = re.compile(rf'\b({_RESULT_NUM})\.\s*{_RESULT_WORD}\b(?!\.\w)')
RESULT_REFERENCE_PATTERNS = [re.compile(_RESULT_PREFIX + _LIST_NUMBER), RESULT_ORDINAL]
QUICK_RESULT_REFERENCE_PATTERN = re.compile("|".join(pattern.pattern for pattern in RESULT_REFERENCE_PATTERNS))


def is_result_reference(query: str) -> bool:
    """Whether the query refers to a numbered search result ("ergebnis 1", "quellen 2, 3")."""
    return bool(QUICK_RESULT_REFERENCE_PATTERN.search(query.lower()))


# A referenced number list: "quellen 2, 3 und 5", "ergebnis 1 und 2",
# "sources 1-3", "result 2 and result 4". Only numbers that continue the list
# count: in "fasse quelle 2 in 3 sätzen zusammen" the 3 is not a source.
RESULT_NUMBER_LIST = re.compile(
    rf'{_RESULT_PREFIX}({_LIST_NUMBER}'
    rf'(?:\s*(?:,|;|&|\+|-|–|und|and|sowie|bis|to|or|oder)\s*(?:{_RESULT_WORD}\s*)?{_LIST_NUMBER})*)'
)
_RESULT_RANGE = re.compile(rf'({_RESULT_NUM})\s*(?:-|–|bis|to)\s*(?:{_RESULT_WORD}\s*)?({_RESULT_NUM})')
_RESULT_NUMBER = re.compile(r'\d+')


def extract_result_numbers(query: str) -> list[int]:
    """Sorted, de-duplicated result numbers a query references (1-20 for ranges)."""
    query_lower = query.lower()
    nums: set[int] = set()
    for match in RESULT_NUMBER_LIST.finditer(query_lower):
        listed = match.group(1)
        for start, end in _RESULT_RANGE.findall(listed):
            low, high = sorted((int(start), int(end)))
            if high - low <= 20:
                nums.update(range(low, high + 1))
        nums.update(int(n) for n in _RESULT_NUMBER.findall(listed))
    nums.update(int(n) for n in RESULT_ORDINAL.findall(query_lower))
    return sorted(nums)

# Follow-up detection patterns
FOLLOWUP_PATTERNS = [
    re.compile(r'\b(wo|was|wer|wie|warum|wann|welche?)\b'),
    re.compile(r'\b(where|what|who|how|why|when|which)\b'),
    re.compile(r'\b(mehr|details?|genauer|weiter)\b'),
    re.compile(r'\b(more|details?|further)\b')
]

# Query operators that route a query into the OSINT flow. Shared by the CLI,
# the API, and the agent's tools flow so routing cannot drift between them.
OSINT_OPERATORS = [
    "email:", "phone:", "phonenumber:", "domain:", "ip:", "username:",
    "site:", "inurl:", "intext:", "intitle:", "filetype:",
]

# Same rules as OSINTQueryParser: the operator starts a word ("zip:", "ship:",
# "website:" are not "ip:"/"site:") and a value follows directly ("site: in
# Google" is prose about the operator, not a use of it). The parser's email
# operator also accepts a space before the value ("email: max@firma.de"), so
# that form routes too when an address follows.
_OSINT_OPERATOR_RE = re.compile(
    r"(?<![\w-])(?:(?:" + "|".join(re.escape(op) for op in OSINT_OPERATORS) + r")\S"
    r"|email:\s+[^\s@]+@[^\s@]+\.\w)"
)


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
