"""Pre-flight prompt truncation shared by the local and cloud LLM clients.

Uses a fast 4-characters-per-token estimate so the client layer does not need
tiktoken. Old turns are dropped before shortening the latest question in the
middle: prompts built by the agent put the retrieved context first and the
actual question last, so keeping head and tail preserves the question.
"""
import logging
from typing import Any

from core.model_registry import get_model_context_window, provider_name
from core.ollama_limits import supported_window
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
) -> tuple[int, int, int]:
    """Derive safe token budgets from an ``llm`` config section and the model window.

    Returns:
        ``(context_window, safe_max_tokens, response_reserve)``: the model's
        context window (``llm.context_window`` overrides the registry when > 0,
        and an installed Ollama model never gets more than it supports),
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

    requested = context_window
    if provider_name(provider) == "ollama":
        context_window = supported_window(llm_config.get("base_url"), model_name, context_window)

    if context_window < 2:
        raise ValueError("Context window needs room for both input and output")
    # The usual minimum output allowance cannot consume the entire window.
    minimum_output = min(64, max(1, context_window // 2))
    safe_max_tokens = min(configured_max_tokens, max(minimum_output, context_window - 512))
    if context_window < requested:
        # The answer length was chosen for the larger window. Left at nearly
        # the whole smaller one, it would push out instructions and sources.
        safe_max_tokens = min(safe_max_tokens, max(minimum_output, context_window // 4))
        logger.warning(
            "Model %s supports %d context tokens, not the configured %d. Using %d.",
            model_name, context_window, requested, context_window,
        )
    if safe_max_tokens < configured_max_tokens:
        logger.warning(
            "Configured llm.max_tokens=%d exceeds safe generation budget for model window=%d. "
            "Using %d instead.",
            configured_max_tokens,
            context_window,
            safe_max_tokens,
        )

    response_reserve = default_response_reserve(context_window, safe_max_tokens)
    if context_window < requested:
        response_reserve = max(response_reserve, safe_max_tokens)

    return context_window, safe_max_tokens, response_reserve
