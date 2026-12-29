"""Decode Ollama /api/generate replies independently of HTTP transport."""

import json
import re
from collections.abc import Iterable, Iterator
from typing import Any

_THINK_BLOCK = re.compile(r"<think>.*?(?:</think>|$)", re.DOTALL)
_MAX_RETRY_BUDGET = 16384


def generate_text(reply: dict[str, Any]) -> str:
    """Read a full reply or a stream chunk, including metadata-only frames."""
    if not isinstance(reply, dict):
        raise ValueError("Expected an Ollama JSON object")
    if reply.get("error"):
        # Avoid echoing provider details (possibly including prompt data).
        raise ValueError("Ollama reported a generation error")
    text = reply.get("response", "")
    if not isinstance(text, str):
        raise ValueError("Expected Ollama response text")
    return text


def iter_generate_chunks(lines: Iterable[bytes | str]) -> Iterator[tuple[dict[str, Any], str]]:
    """Yield each NDJSON frame and its text, including the final usage frame."""
    for line in lines:
        if not line.strip():
            continue
        reply = json.loads(line)
        yield reply, generate_text(reply)
        if reply.get("done"):
            return
    raise ValueError("Ollama stream ended before the final frame")


def decision_text(text: str) -> str:
    """Remove reasoning leaked into a routing decision by older models."""
    return _THINK_BLOCK.sub("", text).strip() if "<think>" in text else text


def retry_budget(budget: int) -> int:
    """Double the reasoning budget up to the cap, preserving larger user limits."""
    return max(budget, min(budget * 2, _MAX_RETRY_BUDGET))
