"""LLM provider registry shared by the startup setup and the settings editor."""
import re
from dataclasses import dataclass

from cli.ui import console
from core.model_registry import DEFAULT_OLLAMA_BASE_URL, DEFAULT_OLLAMA_MODEL, default_model_for, provider_name
from core.ollama_http import normalize_base_url

_MODEL_COMPONENT = re.compile(r"[a-zA-Z0-9._:-]+")


def valid_model_name(value: str) -> bool:
    """Allow namespaced model names and registries, excluding paths and markup."""
    return isinstance(value, str) and all(
        part not in (".", "..") and _MODEL_COMPONENT.fullmatch(part)
        for part in value.split("/")
    )


DEFAULT_PROVIDER = "ollama"
SUGGESTED_OLLAMA_MODELS = (DEFAULT_OLLAMA_MODEL, "qwen3:4b", "deepseek-r1:8b", "llama3.1:8b")


@dataclass(frozen=True)
class Provider:
    """Static facts about one LLM provider."""

    name: str
    description: str
    default_model: str
    needs_api_key: bool = True
    # One-line model overview; empty when the models are discovered at runtime
    model_hint: str = ""

    @property
    def api_key_env(self) -> str:
        """Name of the environment variable that holds the provider's API key."""
        return api_key_env_var(self.name)


PROVIDERS: dict[str, Provider] = {
    provider.name: provider
    for provider in (
        Provider(
            "ollama",
            "Local models (free, requires Ollama running)",
            DEFAULT_OLLAMA_MODEL,
            needs_api_key=False,
        ),
        Provider(
            "openai",
            "GPT models (API key required)",
            default_model_for("openai"),
            model_hint="OpenAI Models: gpt-4o-mini (fast, cheap), gpt-4o, gpt-4.1, gpt-4.1-mini",
        ),
        Provider(
            "anthropic",
            "Claude models (API key required)",
            default_model_for("anthropic"),
            model_hint=(
                "Anthropic Models: claude-opus-4-8 (most capable), "
                "claude-sonnet-4-6 (balanced), claude-haiku-4-5 (fast, cheap)"
            ),
        ),
        Provider(
            "groq",
            "Open models with fast inference (free tier available)",
            default_model_for("groq"),
            model_hint="Groq Models: llama-3.3-70b-versatile, llama-3.1-8b-instant, openai/gpt-oss-20b",
        ),
    )
}
PROVIDER_NAMES: list[str] = list(PROVIDERS)


def api_key_env_var(provider: str) -> str:
    """Environment variable name for a provider's API key (``OPENAI_API_KEY``)."""
    return f"{provider.upper()}_API_KEY"


def configured_provider(config: dict) -> str:
    """The LLM provider named in the config (``llm.provider``), or the default."""
    return provider_name(config.get("llm", {}).get("provider", DEFAULT_PROVIDER))


def needs_api_key(provider: str) -> bool:
    """True for known cloud providers that authenticate with an API key."""
    known = PROVIDERS.get(provider)
    return known is not None and known.needs_api_key


def ollama_base_url(llm_config: dict) -> str:
    """Configured Ollama server URL without a trailing slash."""
    return normalize_base_url(llm_config.get("base_url", DEFAULT_OLLAMA_BASE_URL))


def print_provider_overview() -> None:
    """List the available providers with a one-line description each."""
    for provider in PROVIDERS.values():
        console.print(f"  [dim]• {provider.name} - {provider.description}[/dim]")
