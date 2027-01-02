"""Cloud LLM clients for OpenAI, Anthropic, and Groq."""
import importlib
import logging
import os
import time
from abc import ABC, abstractmethod
from collections.abc import Callable
from typing import Any, NamedTuple

from core import telemetry
from core.llm_protocol import LLMClient
from core.model_registry import (
    DEFAULT_OLLAMA_BASE_URL,
    claude_accepts_sampling_params,
    claude_thinks_by_default,
    default_model_for,
    get_model_context_window,
    provider_name,
)
from core.ollama_limits import supported_window
from core.ollama_response import retry_budget
from core.prompt_budget import compute_token_budgets, fit_messages_to_budget, redact_message_urls
from utils.sanitize import redact_urls_in_text

logger = logging.getLogger("crawllama")


def _emit_usage(
    response: Any,
    provider: str,
    request_model: str,
    started_ns: int,
    *,
    input_field: str,
    output_field: str,
    finish_reason: Callable[[Any], Any],
) -> None:
    """Emit an ``llm.completed`` event from a provider response.

    ``input_field``/``output_field`` name the token counts on ``response.usage``
    and ``finish_reason`` reads the stop reason from the response. Guarded and
    no-op unless an arena telemetry sink is installed; never affects the
    returned text.
    """
    try:
        usage = getattr(response, "usage", None)
        telemetry.emit_llm(
            provider=provider,
            request_model=request_model,
            response_model=getattr(response, "model", None),
            input_tokens=getattr(usage, input_field, None),
            output_tokens=getattr(usage, output_field, None),
            finish_reason=finish_reason(response),
            token_source="provider",  # nosec B106 - provenance label, not a credential
            duration_ns=time.monotonic_ns() - started_ns,
        )
    except Exception:  # noqa: BLE001  # nosec B110 - telemetry must never break generation
        pass


def _first_choice_finish_reason(response: Any) -> Any:
    choice = (getattr(response, "choices", None) or [None])[0]
    return getattr(choice, "finish_reason", None)


def _emit_openai_style_usage(response: Any, provider: str, request_model: str, started_ns: int) -> None:
    """Emit an ``llm.completed`` event from an OpenAI/Groq-shaped response."""
    _emit_usage(
        response, provider, request_model, started_ns,
        input_field="prompt_tokens",
        output_field="completion_tokens",
        finish_reason=_first_choice_finish_reason,
    )


def _emit_anthropic_usage(response: Any, request_model: str, started_ns: int) -> None:
    """Emit an ``llm.completed`` event from an Anthropic-shaped response."""
    _emit_usage(
        response, "anthropic", request_model, started_ns,
        input_field="input_tokens",
        output_field="output_tokens",
        finish_reason=lambda resp: getattr(resp, "stop_reason", None),
    )


class BaseLLMClient(ABC):
    """Abstract base class of the cloud clients.

    Code that accepts any client, including Ollama, annotates it as
    :class:`core.llm_protocol.LLMClient`.
    """

    @abstractmethod
    def generate(self, prompt: str, system_prompt: str | None = None, **kwargs: Any) -> str:
        """Generate completion from prompt."""

    @abstractmethod
    def chat(self, messages: list, **kwargs) -> str:
        """Chat completion with message history."""


class _CloudSDKClient(BaseLLMClient):
    """Shared setup for SDK-backed cloud providers.

    Subclasses only declare their provider metadata; key lookup, context-window
    resolution and the Tor-aware SDK construction live here once.
    """

    provider: str = ""          # registry/telemetry id, e.g. "openai"
    display_name: str = ""      # human-readable name for logs and errors
    api_key_env: str = ""       # environment variable holding the key
    sdk_module: str = ""        # importable package, e.g. "openai"
    sdk_class: str = ""         # client class inside that package
    default_model: str = ""
    context_window: int = 0

    def __init__(
        self,
        api_key: str | None = None,
        model: str | None = None,
        temperature: float = 0.7,
        max_tokens: int = 4096,
        context_window: int = 0
    ):
        """
        Initialize the provider client.

        Args:
            api_key: API key (falls back to the provider's env var)
            model: Model name (defaults to ``default_model``)
            temperature: Sampling temperature
            max_tokens: Maximum tokens to generate
            context_window: Override for the model's context window (0 = registry)
        """
        self.api_key = api_key or os.getenv(self.api_key_env)
        if not self.api_key:
            raise ValueError(
                f"{self.display_name} API key required. Set {self.api_key_env} in .env"
            )

        self.model = model or self.default_model
        self.temperature = temperature
        self.max_tokens = max_tokens
        self.context_window = get_model_context_window(
            self.model,
            self.provider,
            context_window if context_window > 0 else None,
        )

        try:
            sdk_module = importlib.import_module(self.sdk_module)
            sdk_cls = getattr(sdk_module, self.sdk_class)
        except ImportError:
            raise ImportError(
                f"{self.sdk_module} package not installed. Run: pip install {self.sdk_module}"
            ) from None
        from core.cloud_http import create_cloud_sdk

        self.client = create_cloud_sdk(sdk_cls, sdk_module.DefaultHttpxClient, api_key=self.api_key)
        logger.info(
            f"{self.display_name} client initialized: {self.model} "
            f"(context_window={self.context_window})"
        )

    def close(self) -> None:
        """Release the SDK's HTTP transport."""
        self.client.close()

    def _chat_request(
        self, messages: list, options: dict[str, Any], system_prompt: str | None = None
    ) -> dict[str, Any]:
        """Reserve the same number of output tokens that the SDK will request."""
        limit = options.get("max_tokens", self.max_tokens)
        reserve = self.max_tokens if limit is None else limit
        messages = [redact_message_urls(message) for message in messages]
        return {
            "model": self.model,
            "max_tokens": limit,
            "messages": fit_messages_to_budget(messages, self.context_window, reserve, system_prompt),
        }


class _OpenAICompatibleClient(_CloudSDKClient):
    """Chat-completions API shared by OpenAI and Groq."""

    def generate(self, prompt: str, system_prompt: str | None = None, **kwargs: Any) -> str:
        """Generate completion from prompt."""
        messages = []
        if system_prompt:
            messages.append({"role": "system", "content": system_prompt})
        messages.append({"role": "user", "content": prompt})

        return self.chat(messages, **kwargs)

    def chat(self, messages: list, **kwargs) -> str:
        """Chat completion with message history."""
        request = self._chat_request(messages, kwargs)
        request["temperature"] = kwargs.get("temperature", self.temperature)
        started_ns = time.monotonic_ns()
        try:
            response = self.client.chat.completions.create(**request)
            _emit_openai_style_usage(response, self.provider, self.model, started_ns)
            # content is None for refusals/tool calls; callers .strip() the text.
            # Some compatible providers answer a filtered prompt with no choices.
            if not response.choices:
                return ""
            return response.choices[0].message.content or ""
        except Exception as e:
            logger.error("%s API error (%s)", self.display_name, type(e).__name__)
            raise


class OpenAIClient(_OpenAICompatibleClient):
    """OpenAI GPT client (gpt-4o-mini, gpt-4o, gpt-4.1, ...)."""

    provider = "openai"
    display_name = "OpenAI"
    api_key_env = "OPENAI_API_KEY"
    sdk_module = "openai"
    sdk_class = "OpenAI"
    default_model = default_model_for("openai")


class GroqClient(_OpenAICompatibleClient):
    """Groq fast inference client (llama-3.3-70b-versatile, llama-3.1-8b-instant, ...)."""

    provider = "groq"
    display_name = "Groq"
    api_key_env = "GROQ_API_KEY"
    sdk_module = "groq"
    sdk_class = "Groq"
    default_model = default_model_for("groq")


class AnthropicClient(_CloudSDKClient):
    """Anthropic Claude client (claude-opus-4-8, claude-sonnet-4-6, claude-haiku-4-5, ...)."""

    provider = "anthropic"
    display_name = "Anthropic"
    api_key_env = "ANTHROPIC_API_KEY"
    sdk_module = "anthropic"
    sdk_class = "Anthropic"
    default_model = default_model_for("anthropic")

    def generate(self, prompt: str, system_prompt: str | None = None, **kwargs: Any) -> str:
        """Generate completion from prompt."""
        messages = [{"role": "user", "content": prompt}]
        return self.chat(messages, system_prompt=system_prompt, **kwargs)

    def chat(self, messages: list, system_prompt: str | None = None, **kwargs) -> str:
        """Chat completion with message history.

        ``purpose="decision"`` marks short internal calls. Models that always
        reason get low effort and the full budget for them: the callers' caps
        of a few tokens would be used up before the first word of the answer.
        """
        thinks = claude_thinks_by_default(self.model)
        if system_prompt:
            system_prompt = redact_urls_in_text(system_prompt, for_sharing=True)
        decision = thinks and kwargs.get("purpose") == "decision"
        if decision:
            kwargs.pop("max_tokens", None)
        request = self._chat_request(messages, kwargs, system_prompt)
        if decision:
            request["output_config"] = {"effort": "low"}
        if system_prompt:
            request["system"] = system_prompt
        if claude_accepts_sampling_params(self.model):
            request["temperature"] = kwargs.get("temperature", self.temperature)
        try:
            text, stop_reason = self._create_message(request)
            if thinks and stop_reason == "max_tokens" and not text.strip():
                budget = request["max_tokens"]
                increased = retry_budget(budget)
                if increased > budget:
                    logger.warning("Reasoning used the whole budget (%d tokens) - retrying with %d", budget, increased)
                    retry = self._chat_request(messages, {"max_tokens": increased}, system_prompt)
                    text, stop_reason = self._create_message({**request, **retry})
        except Exception as e:
            logger.error("%s API error (%s)", self.display_name, type(e).__name__)
            raise
        if stop_reason == "refusal":
            logger.warning("%s declined the request", self.display_name)
        return text

    def _create_message(self, request: dict[str, Any]) -> tuple[str, str | None]:
        """Send one request; return its text and stop reason."""
        started_ns = time.monotonic_ns()
        response = self.client.messages.create(**request)
        _emit_anthropic_usage(response, self.model, started_ns)
        # All text blocks: content can be empty, or start with a non-text
        # block (e.g. thinking), where content[0].text raised.
        text = "".join(
            getattr(block, "text", None) or "" for block in (response.content or [])
            if getattr(block, "type", "text") == "text"
        )
        return text, getattr(response, "stop_reason", None)


def get_llm_client(provider: str, **kwargs) -> LLMClient:
    """
    Factory function to get LLM client by provider name.

    Args:
        provider: Provider name ('openai', 'anthropic', 'groq', 'ollama')
        **kwargs: Additional arguments for client initialization

    Returns:
        LLM client instance

    Example:
        >>> client = get_llm_client('openai', model='gpt-4')
        >>> response = client.generate("Hello, world!")
    """
    provider = provider_name(provider)

    if provider == "openai":
        return OpenAIClient(**kwargs)
    if provider == "anthropic":
        return AnthropicClient(**kwargs)
    if provider == "groq":
        return GroqClient(**kwargs)
    if provider == "ollama":
        from core.llm_client import OllamaClient
        return OllamaClient(**kwargs)
    raise ValueError(f"Unknown provider: {provider}. Supported: openai, anthropic, groq, ollama")


def create_llm_client_from_config(
    llm_config: dict[str, Any],
    *,
    model: str | None = None,
    max_tokens: int | None = None,
    context_window: int | None = None,
) -> LLMClient:
    """Create an Ollama or cloud LLM client from a config "llm" section.

    This is the single place that knows how to turn configuration into a
    client; every entry point (CLI, API, agents) should use it so client
    construction cannot drift between them.

    The keyword arguments override the config values; agents use them to pass
    token budgets computed from the model registry.
    """
    provider = provider_name(llm_config.get("provider", "ollama"))
    model = model or llm_config.get("model") or default_model_for(provider)
    temperature = llm_config.get("temperature", 0.7)
    if context_window is None:
        context_window = llm_config.get("context_window") or None
    requested = context_window
    if provider == "ollama" and context_window:
        context_window = supported_window(llm_config.get("base_url"), model, context_window)
    if max_tokens is None:
        max_tokens = llm_config.get("max_tokens", 4096)
        if context_window and (max_tokens >= context_window or context_window != requested):
            _, max_tokens, _ = compute_token_budgets(
                {**llm_config, "context_window": requested}, provider, model
            )

    if provider == "ollama":
        kwargs: dict[str, Any] = {
            "base_url": llm_config.get("base_url", DEFAULT_OLLAMA_BASE_URL),
            "model": model,
            "temperature": temperature,
            "max_tokens": max_tokens,
            "timeout": llm_config.get("timeout", 120),
            "max_requests_per_minute": llm_config.get("max_requests_per_minute", 60),
        }
        if context_window is not None:
            kwargs["num_ctx"] = context_window
        if llm_config.get("seed") is not None:
            kwargs["seed"] = int(llm_config["seed"])
        if llm_config.get("think") is not None:
            kwargs["think"] = bool(llm_config["think"])
        if "keep_alive" in llm_config:
            kwargs["keep_alive"] = llm_config["keep_alive"]
        if "unload_on_exit" in llm_config:
            kwargs["unload_on_exit"] = bool(llm_config["unload_on_exit"])
        return get_llm_client("ollama", **kwargs)

    kwargs = {
        "model": model,
        "temperature": temperature,
        "max_tokens": max_tokens,
    }
    if context_window is not None:
        kwargs["context_window"] = context_window
    return get_llm_client(provider, **kwargs)


def apply_hallucination_config(client: LLMClient, config: dict[str, Any]) -> None:
    """Turn on answer checking if the "hallucination_detection" section enables it.

    Only the Ollama client has the check; cloud clients ignore the section.
    """
    section = config.get("hallucination_detection")
    if not isinstance(section, dict) or section.get("enabled") is not True:
        return
    enable = getattr(client, "enable_hallucination_detection", None)
    if enable is None:
        logger.warning("hallucination_detection is enabled but only supported with Ollama")
        return
    enable(section)


class BudgetedLLM(NamedTuple):
    """An LLM client together with the token budgets it was built with."""

    client: LLMClient
    provider: str  # as configured (not lower-cased)
    model_name: str
    context_window: int
    response_reserve: int


def create_budgeted_llm_client(llm_config: dict[str, Any]) -> BudgetedLLM:
    """Create the client for an "llm" config section with registry-derived budgets.

    Shared by SearchAgent and MultiHopReasoningAgent: resolves provider and
    model, clamps the generation budget to the model's context window and
    builds the client with those values.
    """
    provider = llm_config.get("provider", "ollama")
    model_name = llm_config.get("model") or default_model_for(provider)
    context_window, safe_max_tokens, response_reserve = compute_token_budgets(
        llm_config, provider, model_name
    )
    client = create_llm_client_from_config(
        llm_config,
        model=model_name,
        max_tokens=safe_max_tokens,
        context_window=context_window,
    )
    return BudgetedLLM(client, provider, model_name, context_window, response_reserve)
