"""Interactive settings viewer and editor for the CrawlLama CLI.

Extracted from ``main.py`` to keep the entry point focused on argument
parsing and the run loop. ``main`` re-imports :func:`show_settings` and
:func:`edit_settings` from here.
"""
import math
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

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


@dataclass(frozen=True)
class Setting:
    """One row of the settings overview and, if it has an editor, one prompt.

    The type of *default* selects how an answer is parsed: bool, int or float.
    """

    key: str
    label: str
    # Generic prompt, called with the config section and this setting
    edit: Callable[[dict, "Setting"], None] | None = None
    # Flow that needs more than its own value, called with the whole config
    custom: Callable[[dict], None] | None = None
    prompt: str = ""
    default: Any = None
    low: float | None = None
    high: float | None = None
    choices: tuple[str, ...] = ()
    # Name in the change message, if it differs from the label
    name: str = ""
    unit: str = ""
    # Explanation printed before the prompt
    hint: tuple[str, ...] = ()
    # Advice printed after a change
    note: str = ""
    # Store every valid answer, changed or not, without a change message
    silent: bool = False
    # False keeps the default out of a newly created section
    seeded: bool = True
    # Overview value, if it is not the stored one
    show: Callable[[dict], Any] | None = None

    @property
    def change_name(self) -> str:
        return self.name or self.label


@dataclass(frozen=True)
class Category:
    """The settings of one config.json section."""

    name: str  # answer to the category prompt
    section: str
    label: str  # overview column
    title: str  # editor heading
    settings: tuple[Setting, ...]
    # Write the defaults to config.json when the section is missing
    seed: bool = False

    def defaults(self) -> dict:
        return {s.key: s.default for s in self.settings if s.seeded and s.default is not None}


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


def _edit_number(section: dict, setting: Setting) -> None:
    """Prompt for a bounded number; an invalid answer keeps the stored value."""
    current = section.get(setting.key, setting.default)
    raw = Prompt.ask(f"[cyan]{setting.prompt}[/cyan]", default=str(current))
    value = InputValidator._validate_number(raw, type(setting.default), setting.low, setting.high)
    if value is None:
        if setting.silent:
            console.print(f"[yellow]Invalid value, keeping {current}.[/yellow]")
        else:
            console.print(
                f"[red]❌ Invalid value! {setting.change_name} must be between "
                f"{setting.low} and {setting.high}.[/red]"
            )
    elif setting.silent:
        section[setting.key] = value
    elif value != current:
        section[setting.key] = value
        console.print(f"[green][OK] {setting.change_name} changed: {value}[/green]")


def _edit_limit(section: dict, setting: Setting) -> None:
    """Prompt for an integer. Only a non-numeric answer is reported, one out of range is ignored."""
    current = section.get(setting.key, setting.default)
    raw = Prompt.ask(f"[cyan]{setting.prompt}[/cyan]", default=str(current))
    try:
        value = int(raw)
    except ValueError:
        console.print("[yellow]Invalid value, skipping...[/yellow]")
        return
    too_low = setting.low is not None and value < setting.low
    too_high = setting.high is not None and value > setting.high
    if too_low or too_high or value == current:
        return
    section[setting.key] = value
    console.print(f"[green][OK] {setting.change_name} changed: {value}{setting.unit}[/green]")


def _edit_choice(section: dict, setting: Setting) -> None:
    """Prompt for one of the choices; a bool default offers true/false."""
    is_flag = isinstance(setting.default, bool)
    current = section.get(setting.key, setting.default)
    shown = str(current).lower() if is_flag else current
    answer = Prompt.ask(
        f"[cyan]{setting.prompt}[/cyan]",
        choices=["true", "false"] if is_flag else list(setting.choices),
        default=shown,
    )
    if not setting.silent and (not answer or answer == shown):
        return
    section[setting.key] = (answer == "true") if is_flag else answer
    if not setting.silent:
        console.print(f"[green][OK] {setting.change_name} changed: {answer}[/green]")


def _edit_toggle(section: dict, setting: Setting) -> None:
    """Prompt y/n for an on/off setting and report when it changes."""
    current = bool(section.get(setting.key, setting.default))
    enabled = confirm(f"[cyan]{setting.prompt}[/cyan]", default=current)
    if enabled != current:
        section[setting.key] = enabled
        console.print(f"[green][OK] {setting.change_name} {'enabled' if enabled else 'disabled'}[/green]")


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


def _embedding_model_label(rag: dict) -> str:
    """Name the model of the document search; rag.embedding_model itself is unused."""
    model = rag.get("ollama_embedding_model")
    return f"Ollama ({model})" if model else "Local ONNX (all-MiniLM-L6-v2)"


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
            encoder = configured_encoder({**config, "rag": {"ollama_embedding_model": model}})
            assert encoder is not None  # nosec B101 - a non-empty model name always selects Ollama
            encoder(["test"])
        except EmbeddingUnavailable:
            console.print(
                f"[red]{model} did not answer, keeping {current}. Is Ollama running, "
                f"and is the model installed (ollama pull {model})?[/red]"
            )
            return
    config.setdefault("rag", {})["ollama_embedding_model"] = "" if model == _BUILT_IN else model
    console.print(f"[green][OK] Embedding Model changed: {model}[/green]")
    console.print("[dim]The next document search encodes stored documents again, which can take minutes.[/dim]")


# Every setting of the overview in display order, which is also the order of
# the prompts. A setting without ``edit`` or ``custom`` is only displayed.
SETTINGS = (
    Category(name="llm", section="llm", label="LLM", title="LLM", settings=(
        Setting("provider", "Provider", custom=_edit_llm_provider,
                show=lambda llm: llm.get("provider", DEFAULT_PROVIDER)),
        Setting("model", "Model", custom=_edit_llm_model),
        Setting("temperature", "Temperature", _edit_number, prompt="Temperature (0.0-1.0)",
                default=0.7, low=0.0, high=1.0),
        Setting("max_tokens", "Max Tokens", _edit_number, prompt="Max Tokens / Context Size (1000-32000)",
                default=10000, low=1000, high=32000,
                note="[dim]Recommendation: RTX 3080+ → 10k-16k, RTX 3060/70 → 6k-8k, CPU → 2k-4k[/dim]"),
        Setting("stream", "Stream"),
    )),
    Category(name="search", section="search", label="Search", title="Search", settings=(
        Setting("provider", "Provider"),
        Setting("max_results", "Max Results", _edit_number, prompt="Max Search Results (1-100)",
                default=10, low=1, high=100),
        Setting("region", "Region", _edit_choice, prompt="Search Region",
                default="de-de", choices=("de-de", "us-en", "wt-wt", "gb-en", "fr-fr")),
    )),
    Category(name="rag", section="rag", label="RAG", title="RAG", seed=True, settings=(
        Setting("enabled", "Enabled", _edit_toggle, prompt="Enable RAG? (y/n)", default=True, name="RAG"),
        # The prompt stores rag.ollama_embedding_model; the default only seeds the unused key.
        Setting("embedding_model", "Embedding Model", custom=_edit_embedding_model,
                default="nomic-embed-text", show=_embedding_model_label),
        Setting("top_k", "Top K", _edit_number, prompt=f"Top K (Number of RAG documents, 1-{MAX_TOP_K})",
                default=DEFAULT_TOP_K, low=1, high=MAX_TOP_K),
    )),
    Category(name="cache", section="cache", label="Cache", title="Cache", settings=(
        Setting("enabled", "Enabled", _edit_toggle, prompt="Enable cache? (y/n)", default=True, name="Cache"),
        Setting("ttl_hours", "TTL Hours"),
    )),
    Category(name="osint", section="osint", label="OSINT", title="OSINT", seed=True, settings=(
        Setting("max_results", "Max Results", _edit_limit, prompt="OSINT Max Results (1-50)",
                default=20, low=1, high=50, name="OSINT Max Results"),
        Setting("email_search_limit", "Email Search Limit", _edit_limit,
                prompt="Email Search Limit per hour", default=50),
        Setting("phone_search_limit", "Phone Search Limit", _edit_limit,
                prompt="Phone Search Limit per hour", default=50),
        Setting("general_osint_limit", "General OSINT Limit", _edit_limit,
                prompt="General OSINT Limit per hour", default=100),
        Setting("safesearch", "Safesearch", _edit_choice, prompt="Safesearch Mode",
                default="strict", choices=("off", "moderate", "strict"), name="Safesearch Mode", seeded=False,
                hint=(
                    "Safesearch improves search result quality for OSINT investigations",
                    "  • off: No filtering",
                    "  • moderate: Moderate filtering (default DuckDuckGo)",
                    "  • strict: Strict filtering (recommended for best quality)",
                )),
    )),
    Category(name="memory", section="memory", label="Memory", title="Memory Store", seed=True, settings=(
        Setting("enabled", "Enabled", _edit_choice, prompt="Memory Store Enabled (true/false)",
                default=True, name="Memory Store Enabled"),
        Setting("auto_clear_on_clear", "Auto Clear on Clear", _edit_choice,
                prompt="Auto Clear on Clear (true/false)", default=False,
                hint=(
                    "Auto Clear on Clear: Clears Memory Store on 'clear' command",
                    "  • false: Memory persists (recommended for persistent data)",
                    "  • true: Memory is cleared",
                )),
        Setting("max_entries", "Max Entries", _edit_limit, prompt="Max Entries (100-10000)",
                default=1000, low=100, high=10000),
        Setting("max_file_size_mb", "Max File Size (MB)", _edit_limit, prompt="Max File Size in MB (1-100)",
                default=10, low=1, high=100, name="Max File Size", unit=" MB"),
        Setting("file_path", "File Path", default="data/memory.json"),
    )),
    Category(
        name="hallucination", section="hallucination_detection", label="Hallucination",
        title="Hallucination Detection", settings=(
            Setting("enabled", "Enabled", _edit_choice, prompt="Detection Enabled (true/false)",
                    default=False, silent=True),
            Setting("warning_mode", "Warning Mode", _edit_choice,
                    prompt="Warning Mode (silent/log/flag_response/block)", default="flag_response",
                    choices=("silent", "log", "flag_response", "block"), silent=True),
            Setting("hallucination_threshold", "Threshold", _edit_number,
                    prompt="Hallucination Threshold (0.0-1.0)", default=0.7, low=0.0, high=1.0, silent=True),
            Setting("context_alignment_threshold", "Context Alignment", _edit_number,
                    prompt="Context Alignment Threshold (0.0-1.0)", default=0.4, low=0.0, high=1.0, silent=True),
            Setting("fact_checking_enabled", "Fact Checking", _edit_choice,
                    prompt="Fact Checking Enabled (true/false)", default=True, silent=True),
        ),
    ),
    Category(name="ui", section="ui", label="UI Display", title="UI Display", seed=True, settings=(
        Setting("show_adaptive_report", "Show Adaptive Report", _edit_toggle,
                prompt="Show Adaptive Intelligence Report (y/n)", default=True, name="Adaptive Report",
                hint=(
                    "Adaptive Intelligence Report: Shows details after each query",
                    "  • Complexity level (LOW/MID/HIGH)",
                    "  • Selected Agent (SearchAgent/MultiHopReasoningAgent)",
                    "  • Reasoning for agent selection",
                    "  • Confidence score",
                    "  • Processing time and attempts",
                )),
    )),
)
_CATEGORIES = {category.name: category for category in SETTINGS}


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

    for category in SETTINGS:
        section = config.get(category.section, {})
        for index, setting in enumerate(category.settings):
            value = setting.show(section) if setting.show else section.get(setting.key, _UNSET)
            table.add_row(category.label if index == 0 else "", setting.label, str(value))

    console.print("\n")
    console.print(table)
    console.print("\n")


def _edit_category(config: dict, category: Category) -> None:
    """Run the prompts of one category."""
    console.print(f"\n[bold cyan]=== {category.title} Settings ===[/bold cyan]")
    if category.seed:
        config.setdefault(category.section, category.defaults())

    for setting in category.settings:
        if setting.hint:
            console.print("\n" + "\n".join(f"[dim]{line}[/dim]" for line in setting.hint))
        if setting.custom:
            setting.custom(config)
        elif setting.edit:
            # Looked up per setting: a custom flow may have created the section.
            section = config.get(category.section, {})
            before = section.get(setting.key)
            setting.edit(section, setting)
            # A section missing from config.json appears only once it holds a value.
            if section:
                config[category.section] = section
            if setting.note and section.get(setting.key) != before:
                console.print(setting.note)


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

    choice = Prompt.ask(
        "[cyan]Which category do you want to change?[/cyan]",
        choices=[*_CATEGORIES, "all"],
        default="all",
    )
    for category in SETTINGS if choice == "all" else (_CATEGORIES[choice],):
        _edit_category(config, category)

    return config
