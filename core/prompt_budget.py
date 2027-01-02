"""Pre-flight prompt truncation shared by the local and cloud LLM clients.

Uses a fast 4-characters-per-token estimate so the client layer does not need
tiktoken. Old turns are dropped before shortening the latest question in the
middle: prompts built by the agent put the retrieved context first and the
actual question last, so keeping head and tail preserves the question.
"""
import logging
from typing import Any

from core.model_registry import get_model_context_window
from utils.sanitize import redact_urls_in_text
from utils.tokens import CHARS_PER_TOKEN

logger = logging.getLogger("crawllama")

TRUNCATION_MARKER = "\n...[truncated]...\n"


def redact_message_urls(message: dict) -> dict:
    """Redact URL credentials from text parts without changing structured media inputs."""
    content = message.get("content")
    if isinstance(content, str):
        return {**message, "content": redact_urls_in_text(content, for_sharing=True)}
    if isinstance(content, list):
        return {**message, "content": [
            {**block, "text": redact_urls_in_text(block["text"], for_sharing=True)}
            if isinstance(block, dict) and isinstance(block.get("text"), str) else block
            for block in content
        ]}
    return message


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
    """Fit text conversations, retaining instructions and the current turn.

    Keep tool calls and responses together by evicting whole user turns.
    Structured content needs provider-specific sizing and is passed through.
    """
    if context_window <= 0:
        return messages
    max_input_chars = (context_window - max(0, max_tokens)) * CHARS_PER_TOKEN
    if max_input_chars <= 0:
        raise ValueError("No context space left for input")
    if any(m.get("content") is not None and not isinstance(m["content"], str) for m in messages):
        return messages

    sizes = [len(m.get("content") or "") for m in messages]
    total = sum(sizes) + len(system_prompt or "")
    if total <= max_input_chars:
        return messages

    users = [i for i, m in enumerate(messages) if m.get("role") == "user"]
    if not users:
        raise ValueError("Conversation exceeds the input budget without a user turn")
    last = users[-1]
    keep_from = 0
    for boundary in users:
        if total <= max_input_chars:
            break
        for i in range(keep_from, boundary):
            if messages[i].get("role") not in {"system", "developer"}:
                total -= sizes[i]
        keep_from = boundary

    allowed = max_input_chars - (total - sizes[last])
    if allowed < min(1, sizes[last]):
        raise ValueError("Required messages leave insufficient space for the question")

    fitted = []
    for i, message in enumerate(messages):
        if i < keep_from and message.get("role") not in {"system", "developer"}:
            continue
        if i == last and sizes[i] > allowed:
            message = {**message, "content": truncate_middle(message["content"], allowed)}
        fitted.append(message)
    return fitted


def fit_prompt_to_budget(
    prompt: str, context_window: int, max_tokens: int, system_prompt: str | None = None
) -> str:
    """String variant of :func:`fit_messages_to_budget` for single prompts."""
    fitted = fit_messages_to_budget(
        [{"role": "user", "content": prompt}], context_window, max_tokens, system_prompt
    )
    return fitted[0]["content"]


def default_response_reserve(context_window: int, cap: int) -> int:
    """Response share of a window: 20 %, at least 256, at most ``cap`` and the window."""
    return min(cap, max(256, context_window // 5), context_window)


def compute_token_budgets(
    llm_config: dict[str, Any],
    provider: str,
    model_name: str,
    model_limit: int | None = None,
) -> tuple[int, int, int]:
    """Derive safe token budgets from an ``llm`` config section and the model window.

    Args:
        model_limit: largest window the model supports, if known. A larger
            configured or registered window is reduced to it.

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

    if model_limit and context_window > model_limit:
        logger.warning(
            "Model '%s' supports a context window of %d tokens. Using that instead of %d.",
            model_name, model_limit, context_window,
        )
        context_window = model_limit

    if context_window < 2:
        raise ValueError("Context window needs room for both input and output")
    # The usual minimum output allowance cannot consume the entire window.
    minimum_output = min(64, max(1, context_window // 2))
    safe_max_tokens = min(configured_max_tokens, max(minimum_output, context_window - 512))
    if safe_max_tokens < configured_max_tokens:
        logger.warning(
            "Configured llm.max_tokens=%d exceeds safe generation budget for model window=%d. "
            "Using %d instead.",
            configured_max_tokens,
            context_window,
            safe_max_tokens,
        )

    response_reserve = default_response_reserve(context_window, safe_max_tokens)

    return context_window, safe_max_tokens, response_reserve
