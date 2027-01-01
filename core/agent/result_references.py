"""Recognize and parse numbered references to prior search results."""

import re

# Result reference patterns. A result number has one or two digits: "results
# 2024" / "Ergebnisse 2025" are election results of a year, not result #2024.
_RESULT_WORD = r'(?:results?|sources?|ergebnis(?:se)?|quellen?)'
# A number followed by a unit ("results 10 years ago", "ergebnisse 5 tage")
# is a quantity, not a result reference.
_RESULT_NUM_UNIT = (
    r'(?:years?|yrs?|days?|months?|weeks?|hours?|minutes?|seconds?|percent'
    r'|jahre?n?|tage?n?|monate?n?|wochen?|stunden?|minuten?|sekunden?|prozent)\b|%'
)
_RANGE_SEPARATOR = r'(?:-|–|—|bis|to)'
# Check a complete quantity before accepting its first number. Otherwise
# "results 5-10 years ago" and "Ergebnisse 1,5 Prozent" select 5 and 1.
_QUANTITY_TAIL = rf'(?:,\d+|\s*{_RANGE_SEPARATOR}\s*\d+(?:[.,]\d+)?)?\s*(?:{_RESULT_NUM_UNIT})'
_RESULT_NUM = rf'\d{{1,2}}(?!\d)(?!{_QUANTITY_TAIL})'

# Allow compact references such as "quelle2", but keep filenames and
# identifiers such as "results2.csv" and "source2sdk" in the normal query flow.
_LIST_NUMBER = rf'{_RESULT_NUM}(?!\w|\.\w)'
# Also as the result list shows it ("quelle [2]"), "ergebnis #2", "source no. 2"
_MARKED_NUMBER = (
    rf'(?:\[\s*{_LIST_NUMBER}\s*\]|\(\s*{_LIST_NUMBER}\s*\)'
    rf'|(?:#\s*|(?:nr|no)\.\s*|(?:nr|nummer|number)\s+)?{_LIST_NUMBER})'
)
_RESULT_PREFIX = rf'\b{_RESULT_WORD}\s*(?::\s*)?'
RESULT_ORDINAL = re.compile(rf'\b({_RESULT_NUM})\.\s*{_RESULT_WORD}\b(?!\.\w)')
RESULT_REFERENCE_PATTERNS = [re.compile(_RESULT_PREFIX + _MARKED_NUMBER), RESULT_ORDINAL]
QUICK_RESULT_REFERENCE_PATTERN = re.compile("|".join(pattern.pattern for pattern in RESULT_REFERENCE_PATTERNS))


def is_result_reference(query: str) -> bool:
    """Whether the query refers to a numbered search result ("ergebnis 1", "quellen 2, 3")."""
    lowered = query.lower()
    return bool(QUICK_RESULT_REFERENCE_PATTERN.search(lowered)) or _spelled_ordinal(lowered) is not None


_ORDINALS = (
    r'erste[nrs]?|first|1st', r'zweite[nrs]?|second|2nd', r'dritte[nrs]?|third|3rd',
    r'vierte[nrs]?|fourth|4th', r'fünfte[nrs]?|fifth|5th',
)
# Only at the start or after a command, and not "the first source of the Nile":
# "erste" and "first" are ordinary words, unlike a number behind "quelle".
_SPELLED_ORDINAL = re.compile(
    r'^\s*(?:<\s*)?(?:(?:bitte|please)\s+)?'
    r'(?:(?:öffne|zeige?|lies|lade|fasse|erkläre?|open|show|read|load|summari[sz]e|explain)\s+(?:mir\s+|me\s+)?)?'
    r'(?:(?:das|die|the)\s+)?(?:' + '|'.join(f'({words})' for words in _ORDINALS) + r')\s+'
    r'(?:result|source|ergebnis|quelle)\b(?!\s+(?:of|for|in|from|des|der|von|vom|für|im|aus)\b)'
)


def _spelled_ordinal(lowered: str) -> int | None:
    """Result number of "öffne das zweite ergebnis" / "first result", else None."""
    match = _SPELLED_ORDINAL.search(lowered)
    return match.lastindex if match else None


# A referenced number list: "quellen 2, 3 und 5", "ergebnis 1 und 2",
# "sources 1-3", "result 2 and result 4". Only numbers that continue the list
# count: in "fasse quelle 2 in 3 sätzen zusammen" the 3 is not a source.
_CONJUNCTION = r'(?:und|and|sowie|or|oder)'
# "vergleiche quelle 1 mit 3", but not "fasse quelle 1 mit 3 sätzen zusammen"
_COMPARED_WITH = r'\s+(?:mit|with)\s+(?=[\[(#]?\d{1,2}[\])]?\s*(?:$|[?!.,]|(?:und|and)\b))'
_LIST_SEPARATOR = (
    rf'(?:{_COMPARED_WITH}|\s*(?:,\s*{_CONJUNCTION}|[,;&+]|{_CONJUNCTION}|{_RANGE_SEPARATOR})\s*|\s+)'
)
RESULT_NUMBER_LIST = re.compile(
    rf'{_RESULT_PREFIX}({_MARKED_NUMBER}(?:{_LIST_SEPARATOR}(?:{_RESULT_PREFIX})?{_MARKED_NUMBER})*)'
)
# Leave the endpoint available as the start of the next range ("1-3-5").
_RESULT_RANGE = re.compile(rf'(\d+)\s*[\])]?\s*{_RANGE_SEPARATOR}\s*(?:{_RESULT_PREFIX})?[\[(#]?\s*(?=(\d+))')
_RESULT_NUMBER = re.compile(r'\d+')
# "sources 1, 3: who runs the company?". The space after the colon keeps
# scores such as "Ergebnis 3:1" out.
_SOURCE_QUESTION = re.compile(rf'\s*(?:<\s*)?({RESULT_NUMBER_LIST.pattern})\s*:\s+(\S.*)', re.IGNORECASE | re.DOTALL)


def is_source_list(query: str) -> bool:
    """A bare source list requests a URL overview in context-only mode."""
    text = query.strip().lower()
    return bool(RESULT_NUMBER_LIST.fullmatch(text) or RESULT_ORDINAL.fullmatch(text))


def source_question(query: str) -> str | None:
    """The question behind a leading source list ("quellen 1, 3: ..."), else None."""
    match = _SOURCE_QUESTION.fullmatch(query)
    return match.group(3).strip() if match else None


def extract_result_numbers(query: str) -> list[int]:
    """Return unique sorted numbers, expanding ranges with a span of at most 20."""
    chosen = _SOURCE_QUESTION.fullmatch(query)
    if chosen:
        # Numbers inside the question itself choose no further sources.
        query = chosen.group(1)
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
    ordinal = _spelled_ordinal(query_lower)
    if ordinal is not None:
        nums.add(ordinal)
    return sorted(nums)
