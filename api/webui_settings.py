"""Settings the web UI can edit: the fields of the CLI's ``/settings`` editor.

The browser builds its form from :func:`describe`, and :func:`validated` checks
a submitted change against the same table, so a field that is not listed here
(paths, the Ollama address, plugin hashes, Tor) cannot be written.
"""
from __future__ import annotations

import math
from typing import Any

from cli.providers import PROVIDER_NAMES, configured_provider, valid_model_name
from tools.rag_search import DEFAULT_TOP_K, MAX_TOP_K
from tools.search_options import DEFAULT_PROVIDERS

_LIMIT_MAX = 100_000


def _field(key: str, label: str, kind: str, default: Any, **extra: Any) -> dict[str, Any]:
    return {"key": key, "label": label, "type": kind, "default": default, **extra}


SECTIONS: tuple[dict[str, Any], ...] = (
    {"key": "llm", "label": "Model", "fields": (
        _field("provider", "Provider", "choice", "ollama", choices=PROVIDER_NAMES),
        _field("model", "Model", "text", ""),
        _field("temperature", "Temperature", "float", 0.7, min=0, max=1, step=0.1,
               hint="Lower is more factual, higher is more varied."),
        _field("max_tokens", "Max tokens", "int", 10000, min=1000, max=32000,
               hint="RTX 3080 or better: 10k-16k, RTX 3060/70: 6k-8k, CPU: 2k-4k"),
        _field("context_window", "Context window (tokens)", "int", 0, min=0, max=2_000_000, smallest=2048,
               hint="0 chooses it by model. If the model does not fit into the graphics memory, "
                    "a smaller one answers much faster."),
        _field("think", "Think before answering", "switch", None,
               hint="For reasoning models in Ollama. Off answers faster, on can be more accurate. Some models always think."),
        _field("stream", "Stream model output", "bool", False),
    )},
    {"key": "search", "label": "Web search", "fields": (
        _field("provider", "Search provider", "choice", DEFAULT_PROVIDERS[0], choices=list(DEFAULT_PROVIDERS)),
        _field("max_results", "Max results", "int", 10, min=1, max=100),
        _field("region", "Region", "choice", "de-de", choices=["de-de", "us-en", "wt-wt", "gb-en", "fr-fr"]),
    )},
    {"key": "rag", "label": "Local documents", "fields": (
        _field("enabled", "Search local documents", "bool", True),
        _field("top_k", "Documents per answer", "int", DEFAULT_TOP_K, min=1, max=MAX_TOP_K),
    )},
    {"key": "cache", "label": "Cache", "fields": (
        _field("enabled", "Reuse earlier results", "bool", True),
        _field("ttl_hours", "Keep results for (hours)", "float", 24, min=0, max=8760, step=1),
    )},
    {"key": "osint", "label": "OSINT", "fields": (
        _field("max_results", "Max results", "int", 20, min=1, max=50),
        _field("email_search_limit", "Email lookups per hour", "int", 50, min=0, max=_LIMIT_MAX),
        _field("phone_search_limit", "Phone lookups per hour", "int", 50, min=0, max=_LIMIT_MAX),
        _field("general_osint_limit", "Other lookups per hour", "int", 100, min=0, max=_LIMIT_MAX),
        _field("safesearch", "Safe search", "choice", "strict", choices=["off", "moderate", "strict"]),
    )},
    {"key": "memory", "label": "Memory", "fields": (
        _field("enabled", "Use memory", "bool", True),
        _field("auto_clear_on_clear", "Clear memory together with a chat", "bool", False),
        _field("max_entries", "Max entries", "int", 1000, min=100, max=10000),
        _field("max_file_size_mb", "Max file size (MB)", "int", 10, min=1, max=100),
    )},
    {"key": "hallucination_detection", "label": "Answer check", "fields": (
        _field("enabled", "Check answers for hallucinations", "bool", False),
        _field("detection_level", "Level", "choice", "medium", choices=["low", "medium", "high"]),
        _field("warning_mode", "On high risk", "choice", "flag_response",
               choices=["silent", "log", "flag_response", "block"]),
        _field("hallucination_threshold", "Hallucination threshold", "float", 0.7, min=0, max=1, step=0.05),
        _field("context_alignment_threshold", "Context alignment threshold", "float", 0.4, min=0, max=1, step=0.05),
        _field("fact_checking_enabled", "Compare facts with Wikipedia", "bool", True),
        _field("max_processing_time", "Max duration (seconds)", "float", 10.0, min=0.5, max=600, step=0.5),
    )},
    {"key": "ui", "label": "Display", "fields": (
        _field("show_adaptive_report", "Show how each answer was made", "bool", True),
    )},
)
_FIELDS = {(section["key"], field["key"]): field for section in SECTIONS for field in section["fields"]}


def describe(config: dict[str, Any]) -> list[dict[str, Any]]:
    """The form: every section with its fields and their current values."""
    def value(section: str, field: dict[str, Any]) -> Any:
        if (section, field["key"]) == ("llm", "provider"):
            return configured_provider(config)
        stored = config.get(section, {})
        return stored.get(field["key"], field["default"]) if isinstance(stored, dict) else field["default"]

    return [
        {**section, "fields": [{**field, "value": value(section["key"], field)} for field in section["fields"]]}
        for section in SECTIONS
    ]


def _check(field: dict[str, Any], value: Any) -> Any:
    kind, label = field["type"], field["label"]
    if kind == "bool":
        if not isinstance(value, bool):
            raise ValueError(f"{label}: expected on or off")
    elif kind == "switch":  # on, off, or null for the model's own default
        if value is not None and not isinstance(value, bool):
            raise ValueError(f"{label}: expected on, off or the model's default")
    elif kind == "choice":
        if value not in field["choices"]:
            raise ValueError(f"{label}: choose one of {', '.join(field['choices'])}")
    elif kind == "text":
        if not isinstance(value, str) or not value.strip() or not value.isprintable() or len(value) > 200:
            raise ValueError(f"{label}: expected a name")
        return value.strip()
    else:
        allowed = (int,) if kind == "int" else (int, float)
        if type(value) not in allowed or not math.isfinite(value):
            raise ValueError(f"{label}: expected a {'whole ' if kind == 'int' else ''}number")
        if not field["min"] <= value <= field["max"]:
            raise ValueError(f"{label}: must be between {field['min']} and {field['max']}")
        if 0 < value < field.get("smallest", 0):
            raise ValueError(f"{label}: must be 0 or at least {field['smallest']}")
    return value


def validated(changes: dict[str, dict[str, Any]], config: dict[str, Any]) -> dict[str, dict[str, Any]]:
    """Return the accepted changes, or raise ``ValueError`` with a message for the user."""
    result: dict[str, dict[str, Any]] = {}
    for section, values in changes.items():
        for key, value in values.items():
            field = _FIELDS.get((section, key))
            if field is None:
                raise ValueError(f"{section}.{key} can only be changed in the host configuration")
            result.setdefault(section, {})[key] = _check(field, value)
    llm = result.get("llm", {})
    provider = llm.get("provider", configured_provider(config))
    if "provider" in llm and provider != configured_provider(config) and "model" not in llm:
        raise ValueError("Choose a model of the new provider")
    if "model" in llm and provider == "ollama" and not valid_model_name(llm["model"]):
        raise ValueError("Invalid model name")
    return result
