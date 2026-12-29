"""Parse line-oriented decision markers from model replies."""

import math
import re

_NUMBER = r"[+-]?(?:\d+(?:\.\d+)?|\.\d+)"
_SCORE = re.compile(
    rf"(?<![\w.+/-])(?P<value>{_NUMBER})"
    rf"(?:\s*/\s*(?P<scale>{_NUMBER})|\s*(?P<percent>%|PERCENT\b))?"
    r"(?!\w|\.\d|\s*[/%])"
)


def marker_line(text: str, marker: str) -> str | None:
    """Return the upper-case line suffix, ignoring e.g. INCOMPLETE for COMPLETE."""
    match = re.search(rf"(?<!\w){re.escape(marker)}([^\r\n]*)", text, re.IGNORECASE)
    return match.group(1).upper() if match else None


def parse_marker_flag(text: str, marker: str, default: bool) -> bool:
    """Accept an explicit YES or NO, falling back on missing or ambiguous replies."""
    raw = (marker_line(text, marker) or "").strip(" \t*_`[]")
    match = re.match(r"(YES|NO)\b", raw)
    if not match or set(re.findall(r"\b(?:YES|NO)\b", raw)) == {"YES", "NO"}:
        return default
    return match.group(1) == "YES"


def parse_marker_score(text: str, marker: str, default: float) -> float:
    """Normalize points, percentages and fractions to a score in [0, 1].

    A bare value of 1 denotes full confidence, while 1% denotes 0.01.
    """
    raw = marker_line(text, marker)
    if not raw:
        return default
    match = _SCORE.search(raw)
    if not match:
        return default

    value = float(match["value"])
    if not math.isfinite(value):
        return default
    if match["scale"]:
        scale = float(match["scale"])
        if not math.isfinite(scale) or scale <= 0:
            return default
        value /= scale
    elif match["percent"] or value > 1:
        value /= 100
    return max(0.0, min(1.0, value))
