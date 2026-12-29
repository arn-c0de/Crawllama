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
_RESULT_PREFIX = rf'\b{_RESULT_WORD}\s*(?::\s*)?'
RESULT_ORDINAL = re.compile(rf'\b({_RESULT_NUM})\.\s*{_RESULT_WORD}\b(?!\.\w)')
RESULT_REFERENCE_PATTERNS = [re.compile(_RESULT_PREFIX + _LIST_NUMBER), RESULT_ORDINAL]
QUICK_RESULT_REFERENCE_PATTERN = re.compile("|".join(pattern.pattern for pattern in RESULT_REFERENCE_PATTERNS))


def is_result_reference(query: str) -> bool:
    """Whether the query refers to a numbered search result ("ergebnis 1", "quellen 2, 3")."""
    return bool(QUICK_RESULT_REFERENCE_PATTERN.search(query.lower()))


# A referenced number list: "quellen 2, 3 und 5", "ergebnis 1 und 2",
# "sources 1-3", "result 2 and result 4". Only numbers that continue the list
# count: in "fasse quelle 2 in 3 sätzen zusammen" the 3 is not a source.
_CONJUNCTION = r'(?:und|and|sowie|or|oder)'
_LIST_SEPARATOR = rf'(?:\s*(?:,\s*{_CONJUNCTION}|[,;&+]|{_CONJUNCTION}|{_RANGE_SEPARATOR})\s*|\s+)'
RESULT_NUMBER_LIST = re.compile(
    rf'{_RESULT_PREFIX}({_LIST_NUMBER}(?:{_LIST_SEPARATOR}(?:{_RESULT_PREFIX})?{_LIST_NUMBER})*)'
)
# Leave the endpoint available as the start of the next range ("1-3-5").
_RESULT_RANGE = re.compile(rf'(\d+)\s*{_RANGE_SEPARATOR}\s*(?:{_RESULT_PREFIX})?(?=(\d+))')
_RESULT_NUMBER = re.compile(r'\d+')


def is_source_list(query: str) -> bool:
    """A bare source list requests a URL overview in context-only mode."""
    text = query.strip().lower()
    return bool(RESULT_NUMBER_LIST.fullmatch(text) or RESULT_ORDINAL.fullmatch(text))


def extract_result_numbers(query: str) -> list[int]:
    """Return unique sorted numbers, expanding ranges with a span of at most 20."""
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
