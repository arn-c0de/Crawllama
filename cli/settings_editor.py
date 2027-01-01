"""Interactive settings viewer and editor for the CrawlLama CLI.

Extracted from ``main.py`` to keep the entry point focused on argument
parsing and the run loop. ``main`` re-imports :func:`show_settings` and
:func:`edit_settings` from here.
"""
import math

from rich.prompt import Prompt
from rich.table import Table

from cli.providers import (
    DEFAULT_PROVIDER,
    PROVIDER_NAMES,
    PROVIDERS,
    configured_provider,
    needs_api_key,
    print_provider_overview,
    valid_model_name,
)
from cli.ui import confirm, console
from tools.rag_search import DEFAULT_TOP_K, MAX_TOP_K, EmbeddingUnavailable

# Provider namespaces and Ollama registries can precede the model name.
_MIN_MODEL_NAME_LENGTH = 2

_UNSET = "N/A"

# Answer that selects the English model shipped with the document search
_BUILT_IN = "built-in"

# Section defaults: written to config.json when the section is missing and
# used as the per-key fallback of the prompts below.
_RAG_DEFAULTS = {"enabled": True, "embedding_model": "nomic-embed-text", "top_k": DEFAULT_TOP_K}
_OSINT_DEFAULTS = {
    "max_results": 20,
    "email_search_limit": 50,
    "phone_search_limit": 50,
    "general_osint_limit": 100,
}
_MEMORY_DEFAULTS = {
    "enabled": True,
    "auto_clear_on_clear": False,
    "max_entries": 1000,
    "max_file_size_mb": 10,
    "file_path": "data/memory.json",
}
_UI_DEFAULTS = {"show_adaptive_report": True}
_SEARCH_REGIONS = ["de-de", "us-en", "wt-wt", "gb-en", "fr-fr"]
_SAFESEARCH_MODES = ["off", "moderate", "strict"]

# Settings overview: (category label, config section, [(row label, config key), ...])
_SETTINGS_OVERVIEW = (
    ("LLM", "llm", (
        ("Provider", "provider"),
        ("Model", "model"),
        ("Temperature", "temperature"),
        ("Max Tokens", "max_tokens"),
        ("Stream", "stream"),
    )),
    ("Search", "search", (
        ("Provider", "provider"),
        ("Max Results", "max_results"),
        ("Region", "region"),
    )),
    ("RAG", "rag", (
        ("Enabled", "enabled"),
        ("Embedding Model", "embedding_model"),
        ("Top K", "top_k"),
    )),
    ("Cache", "cache", (
        ("Enabled", "enabled"),
        ("TTL Hours", "ttl_hours"),
    )),
    ("OSINT", "osint", (
        ("Max Results", "max_results"),
        ("Email Search Limit", "email_search_limit"),
        ("Phone Search Limit", "phone_search_limit"),
        ("General OSINT Limit", "general_osint_limit"),
        ("Safesearch", "safesearch"),
    )),
    ("Memory", "memory", (
        ("Enabled", "enabled"),
        ("Auto Clear on Clear", "auto_clear_on_clear"),
        ("Max Entries", "max_entries"),
        ("Max File Size (MB)", "max_file_size_mb"),
        ("File Path", "file_path"),
    )),
    ("Hallucination", "hallucination_detection", (
        ("Enabled", "enabled"),
        ("Detection Level", "detection_level"),
        ("Warning Mode", "warning_mode"),
        ("Threshold", "hallucination_threshold"),
        ("Context Alignment", "context_alignment_threshold"),
        ("Fact Checking", "fact_checking_enabled"),
        ("Max Processing Time", "max_processing_time"),
    )),
    ("UI Display", "ui", (
        ("Show Adaptive Report", "show_adaptive_report"),
    )),
)
# Rows that do not reflect a config value. rag.embedding_model is unused:
# tools/rag.py uses a fixed local embedding model.
_FIXED_VALUES = {("rag", "embedding_model"): "Local ONNX (all-MiniLM-L6-v2)"}
_DISPLAY_DEFAULTS = {("llm", "provider"): DEFAULT_PROVIDER}


class InputValidator:
    """Input validation helper for settings."""

    @staticmethod
    def _validate_number(value: str, cast, min_val, max_val):
        """Convert *value* with *cast*; None if invalid or outside the bounds."""
        try:
            number = cast(value)
        except ValueError:
            return None
        if isinstance(number, float) and not math.isfinite(number):
            return None
        if min_val is not None and number < min_val:
            return None
        if max_val is not None and number > max_val:
            return None
        return number

    @staticmethod
    def validate_float(value: str, min_val: float | None = None, max_val: float | None = None) -> float | None:
        """Validate and convert string to float within bounds."""
        return InputValidator._validate_number(value, float, min_val, max_val)

    @staticmethod
    def validate_int(value: str, min_val: int | None = None, max_val: int | None = None) -> int | None:
        """Validate and convert string to int within bounds."""
        return InputValidator._validate_number(value, int, min_val, max_val)

    @staticmethod
    def validate_model_name(value: str) -> bool:
        """Validate LLM model name format."""
        if not value or len(value) < _MIN_MODEL_NAME_LENGTH:
            return False
        return valid_model_name(value)


def show_settings(config: dict):
    """
    Display current settings in a formatted way.

    Args:
        config: Configuration dictionary
    """
    table = Table(title="CrawlLama Settings", show_header=True, header_style="bold cyan")
    table.add_column("Category", style="cyan")
    table.add_column("Setting", style="yellow")
    table.add_column("Value", style="green")

    for section_label, section_key, rows in _SETTINGS_OVERVIEW:
        section = config.get(section_key, {})
        for index, (label, key) in enumerate(rows):
            field = (section_key, key)
            if field == ("rag", "embedding_model") and section.get("ollama_embedding_model"):
                value = f"Ollama ({section['ollama_embedding_model']})"
            else:
                value = _FIXED_VALUES.get(field) or section.get(key, _DISPLAY_DEFAULTS.get(field, _UNSET))
            table.add_row(section_label if index == 0 else "", label, str(value))

    console.print("\n")
    console.print(table)
    console.print("\n")


def _ask_int_setting(section: dict, key: str, prompt_label: str, current: int,
                     change_label: str, min_val: int | None = None,
                     max_val: int | None = None, unit: str = "") -> None:
    """Prompt for an integer setting and store it on change.

    Warns on non-numeric input; silently keeps the old value when the input
    is out of range or unchanged.
    """
    raw = Prompt.ask(f"[cyan]{prompt_label}[/cyan]", default=str(current))
    try:
        value = int(raw)
    except ValueError:
        console.print("[yellow]Invalid value, skipping...[/yellow]")
        return
    if min_val is not None and value < min_val:
        return
    if max_val is not None and value > max_val:
        return
    if value == current:
        return
    section[key] = value
    console.print(f"[green][OK] {change_label} changed: {value}{unit}[/green]")


def _ask_bool_setting(section: dict, key: str, prompt_label: str, current: bool,
                      change_label: str) -> None:
    """Prompt for a true/false setting and report when it changes."""
    answer = Prompt.ask(
        f"[cyan]{prompt_label}[/cyan]",
        choices=["true", "false"],
        default=str(current).lower()
    )
    if answer != str(current).lower():
        section[key] = (answer == "true")
        console.print(f"[green][OK] {change_label} changed: {answer}[/green]")


def _ask_toggle(section: dict, key: str, prompt_label: str, change_label: str,
                default: bool = True) -> None:
    """Prompt y/n for an on/off setting and report when it changes."""
    current = section.get(key, default)
    enabled = confirm(f"[cyan]{prompt_label}[/cyan]", default=bool(current))
    if enabled != bool(current):
        section[key] = enabled
        console.print(f"[green][OK] {change_label} {'enabled' if enabled else 'disabled'}[/green]")


def _ask_choice_flag(section: dict, key: str, prompt_label: str, default: bool) -> None:
    """Prompt true/false and always store the answer."""
    answer = Prompt.ask(
        f"[cyan]{prompt_label}[/cyan]",
        choices=["true", "false"],
        default=str(section.get(key, default)).lower()
    )
    section[key] = (answer == "true")


def _ask_float_or_keep(section: dict, key: str, prompt_label: str, current: float,
                       low: float | None = None, high: float | None = None) -> None:
    """Prompt for a float; keep the existing value on invalid or out-of-range input."""
    raw = Prompt.ask(f"[cyan]{prompt_label}[/cyan]", default=str(current))
    value = InputValidator.validate_float(raw, low, high)
    if value is None:
        console.print(f"[yellow]Invalid value, keeping {current}.[/yellow]")
        return
    section[key] = value


def _edit_llm_provider(config: dict) -> None:
    """Prompt for the LLM provider."""
    current_provider = configured_provider(config)
    console.print("\n[dim]Available Providers:[/dim]")
    print_provider_overview()

    new_provider = Prompt.ask(
        "[cyan]LLM Provider[/cyan]",
        choices=PROVIDER_NAMES,
        default=current_provider
    )

    if new_provider == current_provider:
        return

    # The next prompt must not propose the previous provider's model.
    config.setdefault("llm", {}).update(provider=new_provider, model=PROVIDERS[new_provider].default_model)
    console.print(f"[green][OK] Provider changed: {new_provider}[/green]")

    # Show API key requirements for cloud providers
    if needs_api_key(new_provider):
        console.print(f"[yellow]⚠️ {new_provider.title()} requires an API key![/yellow]")
        console.print(f"[dim]Set {PROVIDERS[new_provider].api_key_env} in .env file[/dim]")


def _print_settings_model_suggestions(provider: str, config: dict) -> None:
    """Print provider-specific model suggestions for the settings editor."""
    from cli.bootstrap import _suggest_default_model

    console.print()
    _suggest_default_model(provider, config)


def _edit_llm_model(config: dict) -> None:
    """Prompt for the LLM model (with provider-specific suggestions)."""
    provider = configured_provider(config)
    known = PROVIDERS.get(provider.lower())
    current_model = config.get("llm", {}).get("model") or (known.default_model if known else "")
    _print_settings_model_suggestions(provider, config)

    new_model = Prompt.ask("[cyan]LLM Model[/cyan]", default=current_model)

    if not new_model or new_model == current_model:
        return
    if InputValidator.validate_model_name(new_model):
        config.setdefault("llm", {})["model"] = new_model
        console.print(f"[green][OK] Model changed: {new_model}[/green]")
    else:
        console.print("[red]Invalid model name. Use letters, numbers, dots, colons, hyphens, underscores or slashes.[/red]")


def _prompt_number(
    config: dict,
    section: str,
    key: str,
    default,
    prompt: str,
    label: str,
    validate,
    min_val,
    max_val,
) -> bool:
    """Prompt for a bounded number and store it in ``config[section][key]``.

    *validate* is ``InputValidator.validate_int`` or ``validate_float``.
    Returns True if the value was changed.
    """
    current = config.get(section, {}).get(key, default)
    raw = Prompt.ask(f"[cyan]{prompt}[/cyan]", default=str(current))

    value = validate(raw, min_val, max_val)
    if value is None:
        console.print(f"[red]❌ Invalid value! {label} must be between {min_val} and {max_val}.[/red]")
        return False
    if value == current:
        return False
    config.setdefault(section, {})[key] = value
    console.print(f"[green][OK] {label} changed: {value}[/green]")
    return True


def _prompt_choice(
    config: dict,
    section: str,
    key: str,
    default: str,
    prompt: str,
    label: str,
    choices: list[str],
) -> bool:
    """Prompt for one of *choices* and store it in ``config[section][key]``.

    Returns True if the value was changed.
    """
    current = config.get(section, {}).get(key, default)
    value = Prompt.ask(f"[cyan]{prompt}[/cyan]", choices=choices, default=current)
    if not value or value == current:
        return False
    config.setdefault(section, {})[key] = value
    console.print(f"[green][OK] {label} changed: {value}[/green]")
    return True


def _edit_llm_temperature(config: dict) -> None:
    """Prompt for the LLM temperature."""
    _prompt_number(
        config, "llm", "temperature", 0.7, "Temperature (0.0-1.0)", "Temperature",
        InputValidator.validate_float, 0.0, 1.0,
    )


def _edit_llm_max_tokens(config: dict) -> None:
    """Prompt for the max tokens / context size."""
    if _prompt_number(
        config, "llm", "max_tokens", 10000, "Max Tokens / Context Size (1000-32000)", "Max Tokens",
        InputValidator.validate_int, 1000, 32000,
    ):
        console.print("[dim]Recommendation: RTX 3080+ → 10k-16k, RTX 3060/70 → 6k-8k, CPU → 2k-4k[/dim]")


def _edit_llm_settings(config: dict) -> None:
    """Edit all LLM settings interactively."""
    console.print("\n[bold cyan]=== LLM Settings ===[/bold cyan]")
    _edit_llm_provider(config)
    _edit_llm_model(config)
    _edit_llm_temperature(config)
    _edit_llm_max_tokens(config)


def _edit_search_settings(config: dict) -> None:
    """Edit search settings interactively."""
    console.print("\n[bold cyan]=== Search Settings ===[/bold cyan]")

    _prompt_number(
        config, "search", "max_results", 10, "Max Search Results (1-100)", "Max Results",
        InputValidator.validate_int, 1, 100,
    )

    _prompt_choice(config, "search", "region", "de-de", "Search Region", "Region", _SEARCH_REGIONS)


def _edit_embedding_model(config: dict) -> None:
    """Prompt for the model of the document search. Only a model that answers is stored."""
    current = config.get("rag", {}).get("ollama_embedding_model") or _BUILT_IN
    console.print(
        "[dim]Document search: the built-in model is trained on English. For other languages, "
        "enter an installed Ollama model, e.g. qwen3-embedding:0.6b.[/dim]"
    )
    model = Prompt.ask("[cyan]Embedding Model[/cyan]", default=current).strip()
    if not model or model == current:
        return
    if model != _BUILT_IN:
        if not InputValidator.validate_model_name(model):
            console.print(f"[red]Invalid model name, keeping {current}.[/red]")
            return
        from tools.ollama_embeddings import configured_encoder

        console.print("[dim]Testing the model...[/dim]")
        try:
            configured_encoder({**config, "rag": {"ollama_embedding_model": model}})(["test"])
        except EmbeddingUnavailable:
            console.print(
                f"[red]{model} did not answer, keeping {current}. Is Ollama running, "
                f"and is the model installed (ollama pull {model})?[/red]"
            )
            return
    config.setdefault("rag", {})["ollama_embedding_model"] = "" if model == _BUILT_IN else model
    console.print(f"[green][OK] Embedding Model changed: {model}[/green]")
    console.print("[dim]The next document search encodes stored documents again, which can take minutes.[/dim]")


def _edit_rag_settings(config: dict) -> None:
    """Edit RAG settings interactively."""
    console.print("\n[bold cyan]=== RAG Settings ===[/bold cyan]")

    rag = config.setdefault("rag", dict(_RAG_DEFAULTS))
    _ask_toggle(rag, "enabled", "Enable RAG? (y/n)", "RAG")

    _edit_embedding_model(config)

    _prompt_number(
        config, "rag", "top_k", _RAG_DEFAULTS["top_k"], f"Top K (Number of RAG documents, 1-{MAX_TOP_K})", "Top K",
        InputValidator.validate_int, 1, MAX_TOP_K,
    )


def _edit_cache_settings(config: dict) -> None:
    """Edit cache settings interactively."""
    console.print("\n[bold cyan]=== Cache Settings ===[/bold cyan]")

    # Cache Enabled
    cache = config.get("cache", {})
    _ask_toggle(cache, "enabled", "Enable cache? (y/n)", "Cache")
    if cache:
        config["cache"] = cache


def _edit_osint_settings(config: dict) -> None:
    """Edit OSINT settings interactively."""
    console.print("\n[bold cyan]=== OSINT Settings ===[/bold cyan]")

    osint = config.setdefault("osint", dict(_OSINT_DEFAULTS))

    def current(key: str) -> int:
        return osint.get(key, _OSINT_DEFAULTS[key])

    _ask_int_setting(osint, "max_results", "OSINT Max Results (1-50)",
                     current("max_results"), "OSINT Max Results",
                     min_val=1, max_val=50)
    _ask_int_setting(osint, "email_search_limit", "Email Search Limit per hour",
                     current("email_search_limit"), "Email Search Limit")
    _ask_int_setting(osint, "phone_search_limit", "Phone Search Limit per hour",
                     current("phone_search_limit"), "Phone Search Limit")
    _ask_int_setting(osint, "general_osint_limit", "General OSINT Limit per hour",
                     current("general_osint_limit"), "General OSINT Limit")

    console.print("\n[dim]Safesearch improves search result quality for OSINT investigations[/dim]")
    console.print("[dim]  • off: No filtering[/dim]")
    console.print("[dim]  • moderate: Moderate filtering (default DuckDuckGo)[/dim]")
    console.print("[dim]  • strict: Strict filtering (recommended for best quality)[/dim]")
    _prompt_choice(config, "osint", "safesearch", "strict", "Safesearch Mode", "Safesearch Mode",
                   _SAFESEARCH_MODES)


def _edit_memory_settings(config: dict) -> None:
    """Edit memory store settings interactively."""
    console.print("\n[bold cyan]=== Memory Store Settings ===[/bold cyan]")

    memory = config.setdefault("memory", dict(_MEMORY_DEFAULTS))

    def current(key: str):
        return memory.get(key, _MEMORY_DEFAULTS[key])

    _ask_bool_setting(memory, "enabled", "Memory Store Enabled (true/false)",
                      current("enabled"), "Memory Store Enabled")

    console.print("\n[dim]Auto Clear on Clear: Clears Memory Store on 'clear' command[/dim]")
    console.print("[dim]  • false: Memory persists (recommended for persistent data)[/dim]")
    console.print("[dim]  • true: Memory is cleared[/dim]")
    _ask_bool_setting(memory, "auto_clear_on_clear", "Auto Clear on Clear (true/false)",
                      current("auto_clear_on_clear"), "Auto Clear on Clear")

    _ask_int_setting(memory, "max_entries", "Max Entries (100-10000)",
                     current("max_entries"), "Max Entries",
                     min_val=100, max_val=10000)
    _ask_int_setting(memory, "max_file_size_mb", "Max File Size in MB (1-100)",
                     current("max_file_size_mb"), "Max File Size",
                     min_val=1, max_val=100, unit=" MB")


def _edit_hallucination_settings(config: dict) -> None:
    """Edit hallucination detection settings interactively."""
    console.print("\n[bold cyan]=== Hallucination Detection Settings ===[/bold cyan]")
    hallu_config = config.get("hallucination_detection", {})

    # Enabled
    _ask_choice_flag(hallu_config, "enabled", "Detection Enabled (true/false)", default=False)

    # Detection Level
    hallu_config["detection_level"] = Prompt.ask(
        "[cyan]Detection Level (low/medium/high)[/cyan]",
        choices=["low", "medium", "high"],
        default=hallu_config.get("detection_level", "medium")
    )

    # Warning Mode
    hallu_config["warning_mode"] = Prompt.ask(
        "[cyan]Warning Mode (silent/log/flag_response/block)[/cyan]",
        choices=["silent", "log", "flag_response", "block"],
        default=hallu_config.get("warning_mode", "flag_response")
    )

    # Thresholds
    _ask_float_or_keep(hallu_config, "hallucination_threshold",
                       "Hallucination Threshold (0.0-1.0)",
                       hallu_config.get("hallucination_threshold", 0.7), 0.0, 1.0)
    _ask_float_or_keep(hallu_config, "context_alignment_threshold",
                       "Context Alignment Threshold (0.0-1.0)",
                       hallu_config.get("context_alignment_threshold", 0.4), 0.0, 1.0)

    # Fact Checking
    _ask_choice_flag(hallu_config, "fact_checking_enabled",
                     "Fact Checking Enabled (true/false)", default=True)

    # Max Processing Time
    _ask_float_or_keep(hallu_config, "max_processing_time",
                       "Max Processing Time (seconds)",
                       hallu_config.get("max_processing_time", 10.0))

    config["hallucination_detection"] = hallu_config


def _edit_ui_settings(config: dict) -> None:
    """Edit UI display settings interactively."""
    console.print("\n[bold cyan]=== UI Display Settings ===[/bold cyan]")

    ui = config.setdefault("ui", dict(_UI_DEFAULTS))

    # Show Adaptive Report
    console.print("\n[dim]Adaptive Intelligence Report: Shows details after each query[/dim]")
    console.print("[dim]  • Complexity level (LOW/MID/HIGH)[/dim]")
    console.print("[dim]  • Selected Agent (SearchAgent/MultiHopReasoningAgent)[/dim]")
    console.print("[dim]  • Reasoning for agent selection[/dim]")
    console.print("[dim]  • Confidence score[/dim]")
    console.print("[dim]  • Processing time and attempts[/dim]")
    _ask_toggle(ui, "show_adaptive_report",
                "Show Adaptive Intelligence Report (y/n)", "Adaptive Report")


def edit_settings(config: dict) -> dict:
    """
    Interactive settings editor.

    Args:
        config: Current configuration dictionary

    Returns:
        Updated configuration dictionary
    """
    console.print("\n[bold cyan]Settings Editor[/bold cyan]")
    console.print("[dim]Select the category you want to change[/dim]\n")

    editors = {
        "llm": _edit_llm_settings,
        "search": _edit_search_settings,
        "rag": _edit_rag_settings,
        "cache": _edit_cache_settings,
        "osint": _edit_osint_settings,
        "memory": _edit_memory_settings,
        "hallucination": _edit_hallucination_settings,
        "ui": _edit_ui_settings,
    }
    choice = Prompt.ask(
        "[cyan]Which category do you want to change?[/cyan]",
        choices=[*editors, "all"],
        default="all",
    )
    categories = editors if choice == "all" else [choice]
    for category in categories:
        editors[category](config)

    return config
