"""Model context window registry.

Centralized knowledge of model context window sizes so that
ContextManager and LLM clients can enforce proper token budgets.
"""
import logging

logger = logging.getLogger("crawllama")

# Defaults used wherever the config does not name an Ollama endpoint/model
DEFAULT_OLLAMA_BASE_URL = "http://127.0.0.1:11434"
DEFAULT_OLLAMA_MODEL = "qwen3:8b"

DEFAULT_MODELS = {
    "ollama": DEFAULT_OLLAMA_MODEL,
    "openai": "gpt-4o-mini",
    "anthropic": "claude-opus-4-8",
    "groq": "llama-3.3-70b-versatile",
}


def provider_name(provider: str) -> str:
    """Normalize provider identifiers consistently for startup and model lookup."""
    if not isinstance(provider, str) or not provider.strip():
        raise ValueError("Expected a non-empty provider name")
    return provider.strip().lower()


def default_model_for(provider: str) -> str:
    """Resolve the same default for CLI prompts, clients and token budgets."""
    try:
        return DEFAULT_MODELS[provider_name(provider)]
    except KeyError:
        raise ValueError(f"Unknown provider: {provider}") from None


# Model name -> total context window in tokens
MODEL_CONTEXT_WINDOWS: dict[str, int] = {
    # OpenAI
    "gpt-3.5-turbo": 4096,
    "gpt-3.5-turbo-16k": 16384,
    "gpt-4": 8192,
    "gpt-4-32k": 32768,
    "gpt-4-turbo": 128000,
    "gpt-4o": 128000,
    "gpt-4o-mini": 128000,
    "gpt-4.1": 1047576,
    "gpt-4.1-mini": 1047576,
    # Anthropic (current generation; prefixes cover the minor versions, e.g. 5-6)
    "claude-fable-5": 1000000,
    "claude-mythos-5": 1000000,
    "claude-opus-5": 1000000,
    "claude-sonnet-5": 1000000,
    "claude-haiku-5": 1000000,
    "claude-opus-4-8": 1000000,
    "claude-opus-4-7": 1000000,
    "claude-opus-4-6": 1000000,
    "claude-sonnet-4-6": 1000000,
    "claude-haiku-4-5": 200000,
    # Anthropic (legacy)
    "claude-3-opus-20240229": 200000,
    "claude-3-sonnet-20240229": 200000,
    "claude-3-haiku-20240307": 200000,
    "claude-3-5-sonnet-20241022": 200000,
    # Groq (current generation)
    "llama-3.3-70b-versatile": 131072,
    "llama-3.1-8b-instant": 131072,
    # Groq (legacy)
    "mixtral-8x7b-32768": 32768,
    "llama2-70b-4096": 4096,
    "gemma-7b-it": 8192,
    # Ollama local models
    "qwen2.5:3b": 32768,
    "qwen2.5:7b": 32768,
    "qwen3:4b": 32768,
    "qwen3:8b": 32768,
    "gpt-oss": 131072,
    "deepseek-r1:8b": 32768,
    "llama3:7b": 8192,
    "llama3:8b": 8192,
    "llama3.1:8b": 131072,
    "mistral:7b": 8192,
    "phi3:mini": 4096,
    "phi3:14b": 32768,  # the model allows 128K; kept lower to save memory
}

# Conservative fallback per provider (used when model is unknown)
PROVIDER_DEFAULTS: dict[str, int] = {
    "openai": 4096,
    "anthropic": 200000,
    "groq": 32768,
    "ollama": 4096,
}


# Claude models that still take temperature/top_p/top_k. Opus 4.7 and every
# later generation answer them with HTTP 400, so an unknown (newer) model is
# treated as not accepting them: leaving the parameter out is always valid.
_CLAUDE_SAMPLING_PREFIXES = (
    "claude-2",
    "claude-3",
    "claude-instant",
    "claude-opus-4-0",
    "claude-opus-4-1",
    "claude-opus-4-2025",  # dated ID of Opus 4
    "claude-opus-4-5",
    "claude-opus-4-6",
    "claude-sonnet-4",
    "claude-haiku-4",
)


def claude_accepts_sampling_params(model_name: str) -> bool:
    """Whether a Claude model accepts temperature/top_p sampling parameters."""
    return model_name.startswith(_CLAUDE_SAMPLING_PREFIXES)


def claude_thinks_by_default(model_name: str) -> bool:
    """Whether a Claude model reasons unless told otherwise (Claude 5 and newer).

    The reasoning counts against ``max_tokens``, so a cap sized for the answer
    alone can leave no room for it.
    """
    return not model_name.startswith((*_CLAUDE_SAMPLING_PREFIXES, "claude-opus-4-7", "claude-opus-4-8"))


def get_model_context_window(
    model_name: str,
    provider: str = "ollama",
    config_override: int | None = None,
) -> int:
    """Get the context window size for a model.

    Priority:
      1. config_override (user explicitly set ``context_window`` in config)
      2. Exact match in MODEL_CONTEXT_WINDOWS
      3. Prefix match (e.g. "gpt-4-0613" matches "gpt-4")
      4. PROVIDER_DEFAULTS fallback

    Args:
        model_name: Model identifier (e.g. "gpt-4o-mini", "qwen2.5:3b")
        provider: Provider name ("openai", "ollama", ...)
        config_override: Optional user-configured value (0 or None = auto)

    Returns:
        Context window size in tokens
    """
    if config_override and config_override > 0:
        return config_override

    # Exact match
    if model_name in MODEL_CONTEXT_WINDOWS:
        return MODEL_CONTEXT_WINDOWS[model_name]

    # Longest prefix match (handles versioned models like "gpt-4o-2024-08-06";
    # the shortest prefix "gpt-4" would wrongly win otherwise)
    best_prefix = max(
        (known for known in MODEL_CONTEXT_WINDOWS if model_name.startswith(known)),
        key=len,
        default=None,
    )
    if best_prefix is not None:
        return MODEL_CONTEXT_WINDOWS[best_prefix]

    default = PROVIDER_DEFAULTS.get(provider_name(provider), 4096)
    logger.warning(
        "Unknown model '%s' (provider '%s'). "
        "Using default context window: %d. "
        "Set 'context_window' in config.json llm section to override.",
        model_name, provider, default,
    )
    return default
