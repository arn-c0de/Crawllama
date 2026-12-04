"""Shared constants and regex patterns for SearchAgent."""
import re

# Pre-compiled regex patterns for performance
URL_PATTERN = re.compile(r'https?://[^\s]+')
NAME_PATTERN = re.compile(r'\b[A-ZÄÖÜß][a-zäöüß]+(?: [A-ZÄÖÜß][a-zäöüß]+)+\b')
EMAIL_PATTERN = re.compile(r'\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Z|a-z]{2,}\b')
PHONE_PATTERN = re.compile(r'(?:\+\d{1,3}[\s.-]?)?\(?\d{1,4}\)?[\s.-]?\d{1,4}[\s.-]?\d{1,9}')

# Result reference patterns
RESULT_REFERENCE_PATTERNS = [
    re.compile(r'\bresults?\s+(\d+)\b'),      # result OR results + number
    re.compile(r'\bergebnis(?:se)?\s+(\d+)\b'),  # ergebnis OR ergebnisse + number
    re.compile(r'\bsources?\s+(\d+)\b'),      # source OR sources + number
    re.compile(r'\bquellen?\s+(\d+)\b'),      # quelle OR quellen + number
    re.compile(r'\b(\d+)\.\s*results?\b'),
    re.compile(r'\b(\d+)\.\s*ergebnis(?:se)?\b'),
    re.compile(r'\b(\d+)\.\s*sources?\b'),
    re.compile(r'\b(\d+)\.\s*quellen?\b'),
    re.compile(r'\bresults?:\s*\d+'),
    re.compile(r'\bergebnis(?:se)?:\s*\d+'),
    re.compile(r'\bsources?:\s*\d+'),
    re.compile(r'\bquellen?:\s*\d+'),
    re.compile(r'\bsearch\s+sources?\b'),
    re.compile(r'\bdurchsuche\s+quellen?\b'),
    re.compile(r'\bsearch\s+in\s+sources?\b'),
    re.compile(r'\bsuche\s+in\s+quellen?\b'),
    re.compile(r'\banalyze\s+.*sources?\b'),
    re.compile(r'\banalysiere\s+.*quellen?\b'),
    re.compile(r'\bsummarize\s+.*sources?\b'),
    re.compile(r'\bfasse.*zusammen\s+.*quellen?\b'),
    re.compile(r'\bcompare\s+.*sources?\b'),
    re.compile(r'\bvergleiche\s+.*quellen?\b'),
    re.compile(r'\bin\s+sources?\s+(\d+)\b'),
    re.compile(r'\bin\s+quellen?\s+(\d+)\b'),
    re.compile(r'\bin\s+results?\s+(\d+)\b'),
    re.compile(r'\bin\s+ergebnis(?:se)?\s+(\d+)\b')
]

# Quick boolean check used by the CLI and API entry points to route
# result-reference queries ("quelle 2", "source 3") to the agent, which then
# parses them precisely with the patterns above.
QUICK_RESULT_REFERENCE_PATTERN = re.compile(r'\b(?:quellen?|sources?|ergebnis(?:se)?|results?)\s+\d+')

# Additional patterns
PATTERN_1A = re.compile(r'(?:results?|sources?|ergebnis(?:se)?|quellen?)\s+(\d+)')
PATTERN_1B = re.compile(r'(?:results?|sources?|ergebnis(?:se)?|quellen?):\s*(\d+)')
PATTERN_2 = re.compile(r'\b(\d+)\b')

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
    "email:", "phone:", "domain:", "ip:", "username:",
    "site:", "inurl:", "intext:", "intitle:", "filetype:",
]


def has_osint_operators(query: str) -> bool:
    """Check whether the query contains an explicit OSINT operator."""
    query_lower = query.lower()
    return any(op in query_lower for op in OSINT_OPERATORS)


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
