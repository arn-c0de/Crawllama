"""CLI configuration, provider presets and session-only model overrides."""
import json
from copy import deepcopy
from dataclasses import dataclass
from typing import TypedDict

from cli.errors import CrawllamaException
from cli.providers import configured_provider
from cli.ui import console
from utils.config_file import (
    ConfigConflict,
    locked_config,
    merge_setting,
    read_config,
    read_config_snapshot,
    same_setting,
    stage_config,
    validate_setting,
)
from utils.private_files import file_revision, private_file_writer

# llm.max_tokens defaults; see _has_limits_of
DEFAULT_OLLAMA_TOKENS = 16000
DEFAULT_CLOUD_TOKENS = 2048

class _Limits(TypedDict):
    max_tokens: int
    max_context_length: int
    context_limits: dict[str, int]


# Token/context limits applied when the provider type (local vs cloud) changes
_OLLAMA_LIMITS: _Limits = {
    "max_tokens": DEFAULT_OLLAMA_TOKENS,
    "max_context_length": 16000,
    "context_limits": {
        "small": 4000,
        "medium": 6000,
        "large": 8000,
        "xlarge": 12000,
        "max_storage": 8000,
    },
}
_CLOUD_LIMITS: _Limits = {
    "max_tokens": DEFAULT_CLOUD_TOKENS,
    "max_context_length": 6000,
    "context_limits": {
        "small": 1500,
        "medium": 2500,
        "large": 3500,
        "xlarge": 5000,
        "max_storage": 3000,
    },
}


def load_config(config_path: str = "config.json") -> dict:
    """Load configuration from JSON file."""
    try:
        return read_config(config_path)
    except FileNotFoundError:
        raise CrawllamaException(f"Config file not found: {config_path}", 1) from None
    except json.JSONDecodeError as e:
        raise CrawllamaException(f"Invalid JSON in config file at line {e.lineno}, column {e.colno}", 1) from e
    except (ValueError, OSError) as exc:
        raise CrawllamaException(f"Cannot read configuration ({type(exc).__name__})", 1) from exc


def _has_limits_of(config: dict, limits: _Limits) -> bool:
    """Whether the token settings are the untouched defaults of a provider type.

    ``max_tokens`` alone is ambiguous: an Ollama user may choose 2048 on
    purpose. An adjusted config also carries the matching
    ``max_context_length``, so a different one means the user set the value.
    """
    return (
        config.get("llm", {}).get("max_tokens") == limits["max_tokens"]
        and config.get("security", {}).get("max_context_length") in (None, limits["max_context_length"])
    )


def adjust_config_for_provider(config: dict) -> dict:
    """
    Automatically adjust token limits based on LLM provider.

    Local models (Ollama): High limits (16000+ tokens, large context)
    Cloud APIs (OpenAI, Anthropic, Groq): Lower limits (2048 tokens, smaller context)

    Only a missing max_tokens or the other provider type's defaults are
    replaced; a value the user chose is kept.

    Args:
        config: Configuration dictionary

    Returns:
        Modified config with adjusted limits
    """
    provider = configured_provider(config)
    current_max_tokens = config.get("llm", {}).get("max_tokens")

    if provider == "ollama":
        # Only the other provider's untouched default marks a provider switch;
        # a value the user chose (e.g. 2000 on a CPU-only machine) is kept.
        limits = _OLLAMA_LIMITS
        needs_adjustment = current_max_tokens is None or _has_limits_of(config, _CLOUD_LIMITS)
    else:
        # For cloud providers, if max_tokens is too high (ollama default), adjust it
        limits = _CLOUD_LIMITS
        needs_adjustment = current_max_tokens is None or _has_limits_of(config, _OLLAMA_LIMITS)

    if needs_adjustment:
        config.setdefault("llm", {})["max_tokens"] = limits["max_tokens"]
        config.setdefault("security", {})["max_context_length"] = limits["max_context_length"]
        config["context_limits"] = dict(limits["context_limits"])

    return config


@dataclass
class SessionConfig:
    path: str = "config.json"
    model_override: str | None = None
    override_cleared: bool = False
    stored_model: dict | None = None

    def record_model_choice(self, config: dict) -> None:
        if self.model_override and config.get("llm", {}).get("model") != self.model_override:
            self.override_cleared = True


_session = SessionConfig()


def set_session_config(config_path: str, model_override: str | None = None) -> None:
    """Remember the CLI options for the current session."""
    global _session
    _session = SessionConfig(config_path, model_override or None)


def active_config_path() -> str:
    return _session.path


def model_override_cleared() -> bool:
    return _session.override_cleared


def apply_model_override(config: dict) -> None:
    """Remember the exact file value hidden by --model, including an absent key."""
    if not _session.model_override or _session.override_cleared:
        return
    llm = config.setdefault("llm", {})
    _session.stored_model = {"model": llm["model"]} if "model" in llm else {}
    llm["model"] = _session.model_override


def config_for_saving(config: dict) -> dict:
    """Preserve the file model when exporting an already accepted session config."""
    _session.record_model_choice(config)
    if not _session.model_override or model_override_cleared():
        return config
    stored = load_config(active_config_path()).get("llm", {})
    llm = dict(config["llm"])
    if "model" in stored:
        llm["model"] = stored["model"]
    else:
        llm.pop("model", None)
    return {**config, "llm": llm}


def _merge_edits(stored: dict, previous: dict, edited: dict, *, section: str = "") -> None:
    """Merge a partial edit without overwriting a concurrent change to the same field."""
    for key, value in edited.items():
        if key in previous and same_setting(previous[key], value):
            continue
        validate_setting(section.removesuffix("."), key, value)
        if isinstance(value, dict):
            current = stored.setdefault(key, {})
            old = previous.get(key, {})
            if not isinstance(current, dict) or not isinstance(old, dict):
                raise ConfigConflict("Configuration section changed type")
            _merge_edits(current, old, value, section=f"{section}{key}.")
            continue
        baseline = previous
        if (
            section == "llm." and key == "model" and _session.stored_model is not None
            and not _session.override_cleared and previous.get(key) == _session.model_override
        ):
            baseline = _session.stored_model
        merge_setting(stored, baseline, key, value, allow_create=True)


def save_config(config: dict, config_path: str = "config.json", *, previous: dict | None = None) -> bool:
    """Serialize full saves and interactive merges with other configuration writers."""
    try:
        with locked_config(config_path) as path:
            if previous is None:
                output, revision = config, file_revision(path)
            else:
                output, revision = read_config_snapshot(path)
                _merge_edits(output, previous, config)
            with private_file_writer(path) as stream:
                stage_config(stream, output, path, revision)
    except ConfigConflict:
        console.print("[red][X] Configuration changed or is busy. Reload and retry.[/red]")
        return False
    except (OSError, TypeError, ValueError, RecursionError) as exc:
        console.print(f"[red][X] Error saving configuration ({type(exc).__name__})[/red]")
        return False

    if previous is not None and "model" in config.get("llm", {}):
        if config["llm"]["model"] != previous.get("llm", {}).get("model"):
            _session.record_model_choice(config)
    console.print(f"[green][OK] Configuration saved: {config_path}[/green]")
    return True


def load_and_adjust_config(config_path: str) -> dict:
    """Load the config and auto-adjust token limits based on the provider."""
    config = load_config(config_path)

    # Automatically adjust token limits based on provider (local vs cloud)
    previous = deepcopy(config)
    original_max_tokens = config.get("llm", {}).get("max_tokens")
    config = adjust_config_for_provider(config)

    # Save config if max_tokens was adjusted
    if config.get("llm", {}).get("max_tokens") != original_max_tokens:
        save_config(config, config_path, previous=previous)

    return config
