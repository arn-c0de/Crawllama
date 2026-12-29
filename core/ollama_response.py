"""Decode Ollama /api/generate replies independently of HTTP transport."""

import json
import math
import re
from collections.abc import Iterable, Iterator
from typing import Any

_THINK_TAG = re.compile(r"<(/?)think>", re.IGNORECASE)
_MAX_RETRY_BUDGET = 16384


def _validate_reply(reply: dict[str, Any], *, streaming: bool = False) -> None:
    if not isinstance(reply, dict):
        raise ValueError("Expected an Ollama JSON object")
    if reply.get("error"):
        # Avoid echoing provider details (possibly including prompt data).
        raise ValueError("Ollama reported a generation error")
    if "done" in reply and not isinstance(reply["done"], bool):
        raise ValueError("Invalid Ollama completion flag")
    if not streaming and reply.get("done") is False:
        raise ValueError("Incomplete Ollama reply")


def chat_text(reply: dict[str, Any]) -> str:
    """Extract assistant text from a complete chat response."""
    _validate_reply(reply)
    message = reply.get("message")
    if not isinstance(message, dict) or not isinstance(message.get("content"), str):
        raise ValueError("Expected Ollama chat content")
    return message["content"]


def embedding_vector(reply: dict[str, Any]) -> list[float]:
    """Reject missing vectors and non-finite coordinates before indexing."""
    _validate_reply(reply)
    vector = reply.get("embedding")
    if not isinstance(vector, list) or not vector:
        raise ValueError("Expected a non-empty Ollama embedding")
    try:
        if all(type(x) in (float, int) and math.isfinite(x) for x in vector):
            return vector
    except OverflowError:
        pass
    raise ValueError("Invalid Ollama embedding coordinate")


def generate_text(reply: dict[str, Any], *, streaming: bool = False) -> str:
    """Read a complete reply or one frame from a generation stream."""
    _validate_reply(reply, streaming=streaming)
    if "response" not in reply and not (reply.get("done") or "thinking" in reply):
        raise ValueError("Missing Ollama response text")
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
        yield reply, generate_text(reply, streaming=True)
        if reply.get("done"):
            return
    raise ValueError("Ollama stream ended before the final frame")


def decision_text(text: str) -> str:
    """Remove reasoning leaked into a routing decision by older models."""
    depth = start = 0
    visible = []
    for tag in _THINK_TAG.finditer(text):
        if not depth:
            visible.append(text[start:tag.start()])
        depth = max(0, depth - 1) if tag[1] else depth + 1
        start = tag.end()
    if not start:
        return text
    if not depth:
        visible.append(text[start:])
    return "".join(visible).strip()


def retry_budget(budget: int) -> int:
    """Double the reasoning budget up to the cap, preserving larger user limits."""
    return max(budget, min(budget * 2, _MAX_RETRY_BUDGET))
