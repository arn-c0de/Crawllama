"""Split text documents into passages and store them in the local index."""
from __future__ import annotations

import re
from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass

#: The encoder reads 256 tokens, which is about this much text.
PASSAGE_CHARS = 800
_OVERLAP_CHARS = 100
# Best place to cut first: paragraph, line, sentence, word.
_WHITESPACE = re.compile(r"\s")
_BREAKS = (re.compile(r"\n\s*\n"), re.compile(r"\n"), re.compile(r"(?<=[.!?])\s"), _WHITESPACE)


@dataclass(frozen=True)
class UploadPart:
    source: str
    owner: str
    text: str
    part: int
    parts: int
    upload: str | None


class UploadConflict(ValueError):
    """The part does not match the state of an active upload."""


class UploadEmpty(ValueError):
    """A complete upload had no indexable text."""


class IndexFull(ValueError):
    """The new passages would exceed index capacity."""


_found: ContextVar[list[dict] | None] = ContextVar("crawllama_found_passages", default=None)


@contextmanager
def collect_passages(*, reuse: bool = False) -> Iterator[list[dict]]:
    """Collect the passages that local searches of this query hand to the model."""
    current = _found.get() if reuse else None
    if current is not None:
        yield current
        return
    passages: list[dict] = []
    token = _found.set(passages)
    try:
        yield passages
    finally:
        _found.reset(token)


def note_passages(results: list[dict]) -> list[dict]:
    """Report search *results* to :func:`collect_passages` and return them unchanged."""
    passages = _found.get()
    if passages is not None:
        passages.extend(results)
    return results


def split_text(text: str, size: int = PASSAGE_CHARS, overlap: int = _OVERLAP_CHARS) -> list[str]:
    """Overlapping passages of at most *size* characters, cut at natural breaks."""
    passages = []
    start = 0
    while start < len(text):
        end = min(start + size, len(text))
        if end < len(text):
            for pattern in _BREAKS:
                # Not in the first half: that would make many tiny passages.
                cuts = [match.end() for match in pattern.finditer(text, start + size // 2, end)]
                if cuts:
                    end = cuts[-1]
                    break
        if passage := text[start:end].strip():
            passages.append(passage)
        if end >= len(text):
            break
        start = end - overlap
        # Begin the overlap at a word start, searched in place (no copy of the passage)
        if word := _WHITESPACE.search(text, start, end):
            start = word.end()
    return passages
