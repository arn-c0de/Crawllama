"""Pre-flight prompt truncation shared by the local and cloud LLM clients.

Uses a fast 4-characters-per-token estimate so the client layer does not need
tiktoken. Only the last user message is shortened, and it is cut in the
middle: prompts built by the agent put the retrieved context first and the
actual question last, so keeping head and tail preserves the question.
"""
import logging
from typing import Any

from core.model_registry import get_model_context_window
from utils.tokens import CHARS_PER_TOKEN

logger = logging.getLogger("crawllama")

TRUNCATION_MARKER = "\n...[truncated]...\n"


def truncate_middle(text: str, max_chars: int) -> str:
    """Shorten ``text`` to ``max_chars`` by removing its middle part."""
    if len(text) <= max_chars:
        return text
    if max_chars <= len(TRUNCATION_MARKER):
        return text[-max_chars:] if max_chars > 0 else ""
    keep = max_chars - len(TRUNCATION_MARKER)
    head = keep // 2
    tail = keep - head
    return text[:head] + TRUNCATION_MARKER + text[len(text) - tail:]


def fit_messages_to_budget(
    messages: list[dict],
    context_window: int,
    max_tokens: int,
    system_prompt: str | None = None,
) -> list[dict]:
    """Return a copy of ``messages`` whose estimated size fits the input budget.

    The input budget is ``context_window - max_tokens`` (the rest is reserved
    for the response). Everything except the last user message, including a
    separate ``system_prompt``, counts against the budget unchanged.
    The caller's message dicts are never modified.
    """
    max_input_chars = (context_window - max_tokens) * CHARS_PER_TOKEN
    if context_window <= 0 or max_input_chars <= 0:
        return messages

    total_chars = sum(len(m.get("content") or "") for m in messages)
    total_chars += len(system_prompt or "")
    if total_chars <= max_input_chars:
        return messages

    last_user = next(
        (i for i in range(len(messages) - 1, -1, -1) if messages[i].get("role") == "user"),
        None,
    )
    if last_user is None:
        return messages

    logger.warning(
        "Pre-flight: ~%d tokens exceeds input budget ~%d. Truncating.",
        total_chars // CHARS_PER_TOKEN, max_input_chars // CHARS_PER_TOKEN,
    )
    content = messages[last_user].get("content") or ""
    other_chars = total_chars - len(content)
    allowed = max(0, max_input_chars - other_chars)

    fitted = [dict(m) for m in messages]
    fitted[last_user]["content"] = truncate_middle(content, allowed)
    return fitted


def fit_prompt_to_budget(
    prompt: str, context_window: int, max_tokens: int, system_prompt: str | None = None
) -> str:
    """String variant of :func:`fit_messages_to_budget` for single prompts."""
    fitted = fit_messages_to_budget(
        [{"role": "user", "content": prompt}], context_window, max_tokens, system_prompt
    )
    return fitted[0]["content"]


def compute_token_budgets(
    llm_config: dict[str, Any],
    provider: str,
    model_name: str,
) -> tuple[int, int, int]:
    """Derive safe token budgets from an ``llm`` config section and the model window.

    Returns:
        ``(context_window, safe_max_tokens, response_reserve)``: the model's
        context window (``llm.context_window`` overrides the registry when > 0),
        the generation budget clamped to fit that window, and the share of the
        window to keep free for the response when sizing prompt context.
    """
    configured_max_tokens = llm_config.get("max_tokens", 4096)
    context_window_override = llm_config.get("context_window", 0)
    context_window = get_model_context_window(
        model_name,
        provider,
        context_window_override if context_window_override > 0 else None,
    )

    safe_max_tokens = min(
        configured_max_tokens,
        max(64, context_window - 512),
        context_window,
    )
    if safe_max_tokens < configured_max_tokens:
        logger.warning(
            "Configured llm.max_tokens=%d exceeds safe generation budget for model window=%d. "
            "Using %d instead.",
            configured_max_tokens,
            context_window,
            safe_max_tokens,
        )

    response_reserve = min(
        safe_max_tokens,
        max(256, context_window // 5),
        context_window,
    )
    if response_reserve >= context_window:
        response_reserve = max(64, context_window // 4)

    return context_window, safe_max_tokens, response_reserve
