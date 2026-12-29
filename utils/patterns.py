"""Shared text patterns and tiny normalization helpers.

One canonical copy of patterns that several modules need, so fixes (such as
the former ``[A-Z|a-z]`` TLD class, which also matched a literal "|") cannot
drift between copies.
"""
import functools
import re
from collections.abc import Iterable, Iterator
from typing import Any

# E-mail address inside free text (word-bounded).
# SECURITY (ReDoS): the parts are bounded by the RFC 5321 limits (local part 64,
# domain 255, label 63). Unbounded "+" made findall() quadratic on crawled
# pages: every word boundary in a long "a.a.a..." run rescanned the whole run.
EMAIL_REGEX = r"\b[A-Za-z0-9._%+-]{1,64}@[A-Za-z0-9.-]{1,255}\.[A-Za-z]{2,63}\b"
EMAIL_RE = re.compile(EMAIL_REGEX)

# BeautifulSoup parser for untrusted HTML. The stdlib html.parser is pure
# Python (no XML parser, so no XXE) and stays linear on hostile markup;
# html5lib 1.1 checks duplicate attributes with a linear scan per attribute,
# so one tag with 60k pseudo-attributes ("<a <a <a ...") took over 20 s.
HTML_PARSER = "html.parser"

# Minimum number of digits for a match to count as a phone number.
MIN_PHONE_DIGITS = 6

_NON_DIGIT_RE = re.compile(r"\D")


def digits_only(text: str) -> str:
    """Return only the digits of ``text`` ("+49 (40) 822-0" -> "49408220")."""
    return _NON_DIGIT_RE.sub("", text)


def has_min_phone_digits(text: str, minimum: int = MIN_PHONE_DIGITS) -> bool:
    """True if ``text`` contains at least ``minimum`` digits."""
    return len(digits_only(text)) >= minimum


# C0 controls except \t \n \r, DEL and the C1 range (incl. 8-bit CSI \x9b / OSC \x9d).
_CONTROL_CHARS_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f-\x9f]")


def strip_control_chars(text: str) -> str:
    """Remove terminal control characters from untrusted text; keep tab/newlines.

    SECURITY: web content reaches the CLI, where Rich prints ESC/CSI/OSC
    sequences raw: OSC 52 writes the user's clipboard, SGR 8 hides text and
    OSC 0 retitles the window. Without ESC (and 8-bit CSI/OSC) the remaining
    bytes are inert text.
    """
    return _CONTROL_CHARS_RE.sub("", text)


def keyword_regex(keywords: Iterable[str], whole_word: bool = False) -> re.Pattern:
    """Compile keywords into one regex anchored at word starts.

    Prefix matching keeps inflections ("instructions", "rules") while
    avoiding hits inside other words ("list" in "English", "tell" in
    "intelligence"). ``whole_word`` also anchors the end.
    """
    end = r"\b" if whole_word else ""
    return re.compile(r"\b(?:" + "|".join(map(re.escape, keywords)) + ")" + end)


def contains_any_word(text: str, phrases: list[str]) -> bool:
    """Match lowercase phrases at word boundaries, ignoring case in the input."""
    return bool(phrases) and _whole_word_regex(tuple(phrases)).search(text.lower()) is not None


@functools.lru_cache(maxsize=32)
def _whole_word_regex(phrases: tuple[str, ...]) -> re.Pattern:
    """One compiled alternation per phrase list (the lists are module constants)."""
    return keyword_regex(phrases, whole_word=True)


def unique_by_url(results: Iterable[Any], *, strip: bool = False) -> Iterator[dict]:
    """Yield the result dicts with a not-yet-seen, non-empty ``url``, in order.

    ``strip`` compares the URLs without surrounding whitespace. Items that
    are not dicts are skipped.
    """
    seen: set[str] = set()
    for result in results:
        if not isinstance(result, dict):
            continue
        url = result.get("url") or ""
        if strip:
            url = url.strip()
        if not url or url in seen:
            continue
        seen.add(url)
        yield result
