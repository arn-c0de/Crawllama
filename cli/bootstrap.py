"""Interactive provider setup, startup guidance, logging and cache maintenance."""
import logging
import sys
from copy import deepcopy
from pathlib import Path

from rich.panel import Panel
from rich.prompt import Prompt

from cli.config import (
    active_config_path,
    adjust_config_for_provider,
    config_for_saving,
    load_config,
    model_override_cleared,
    save_config,
    set_session_config,
)
from cli.errors import CrawllamaException
from cli.ollama import fetch_local_ollama_models, stop_ollama_model, with_default_tag
from cli.providers import (
    DEFAULT_OLLAMA_BASE_URL,
    DEFAULT_OLLAMA_MODEL,
    PROVIDER_NAMES,
    PROVIDERS,
    SUGGESTED_OLLAMA_MODELS,
    api_key_env_var,
    needs_api_key,
    print_provider_overview,
    valid_model_name,
)
from cli.startup_checks import _check_ollama_connection, startup_check
from cli.ui import confirm, console
from core.ollama_http import InvalidEndpoint, normalize_base_url
from utils.logger import Logger

# Keep the public bootstrap imports available to existing CLI callers.
__all__ = [
    "CrawllamaException", "active_config_path", "adjust_config_for_provider",
    "clear_configured_cache", "config_for_saving", "fetch_local_ollama_models",
    "load_config", "model_override_cleared", "save_config", "set_session_config",
    "startup_check", "stop_ollama_model",
]

# Longest error excerpt shown in the model hints
_ERROR_PREVIEW_CHARS = 120
_PANEL_RULE = "=" * 70


OLLAMA_SETUP_DOCS = "docs/getting-started/INSTALLATION.md#8-ollama-on-another-host-port-docker-or-wsl"


def _require_config_file(config_path: str) -> None:
    """Exit with a setup hint if the configuration file does not exist."""
    if Path(config_path).is_file():
        return

    console.print(Panel(
        "[bold red]Configuration file 'config.json' not found![/bold red]\n\n"
        "Please run the setup first:\n"
        "- On Windows: [bold]run.bat[/bold]\n"
        "- On Linux/Mac: [bold]run.sh[/bold]",
        title="Setup Required",
        style="red"
    ))
    console.print("[bold]Press Enter to exit...[/bold]")
    try:
        sys.stdin.readline()
    except (EOFError, OSError) as e:
        # stdin not available in non-interactive environment — log and exit
        console.print("[bold yellow]No interactive input available; exiting.[/bold yellow]")
        console.print(f"[dim]stdin readline failed: {e}[/dim]")
    sys.exit(1)


def _configure_logging(config: dict, debug: bool) -> None:
    """Set up the application logger from the config."""
    log_config = config.get("logging", {})
    Logger.configure(
        log_file=log_config.get("file", "logs/app.log"),
        level="DEBUG" if debug else log_config.get("level", "INFO"),
    )
    Logger.get("crawllama")


def _suggest_default_model(provider: str, config: dict) -> str:
    """Print model suggestions for the provider and return a sensible default."""
    known = PROVIDERS.get(provider)
    if known is not None and known.model_hint:
        console.print(f"[dim]{known.model_hint}[/dim]")
        return known.default_model

    # ollama
    local_models, fetch_error = fetch_local_ollama_models(config)

    if local_models:
        console.print(f"[dim]Ollama Models (local): {', '.join(local_models)}[/dim]")
        default_model = local_models[0]
    else:
        console.print("[dim]Ollama Models (local): none detected[/dim]")
        if fetch_error:
            console.print(f"[dim]Could not fetch local models: {fetch_error[:_ERROR_PREVIEW_CHARS]}[/dim]")
        default_model = DEFAULT_OLLAMA_MODEL

    console.print(f"[dim]Ollama Models (suggested): {', '.join(SUGGESTED_OLLAMA_MODELS)}[/dim]")
    return default_model


def _configure_provider_interactively(config: dict) -> None:
    """Direct LLM provider configuration when Ollama is unavailable. Always exits."""
    console.print("\n[bold cyan]Configure LLM Provider:[/bold cyan]\n")

    previous = deepcopy(config)
    # LLM Provider Selection
    console.print("[dim]Available Providers:[/dim]")
    print_provider_overview()
    console.print()

    new_provider = Prompt.ask(
        "[cyan]Select LLM Provider[/cyan]",
        choices=PROVIDER_NAMES,
        default="openai"
    )

    config["llm"]["provider"] = new_provider
    console.print(f"[green][OK] Provider changed to: {new_provider}[/green]\n")

    # Model selection based on provider
    default_model = _suggest_default_model(new_provider, config)
    new_model = Prompt.ask(
        "[cyan]Select Model[/cyan]",
        default=default_model
    )

    config["llm"]["model"] = new_model
    console.print(f"[green][OK] Model changed to: {new_model}[/green]\n")

    # Show API key instructions for cloud providers
    if needs_api_key(new_provider):
        console.print("[yellow]⚠️ Important: Set your API key in .env file:[/yellow]")
        console.print(f"[cyan]{api_key_env_var(new_provider)}=your_api_key_here[/cyan]\n")

    # Auto-adjust token limits
    config = adjust_config_for_provider(config)

    # Save configuration
    if confirm("[cyan]Save settings and restart?[/cyan]"):
        if not save_config(config, active_config_path(), previous=previous):
            sys.exit(1)
        console.print("[green][OK] Settings saved! Please restart the application.[/green]")
    else:
        console.print("[yellow]Settings not saved. Application will exit.[/yellow]")
    sys.exit(0)


def _save_ollama_url(base_url: str, config_path: str, previous_url: str) -> bool:
    """Write only llm.base_url to the config file.

    The in-memory config carries runtime adjustments (provider token limits,
    --model override) that must not end up in config.json.
    """
    return save_config({"llm": {"base_url": base_url}}, config_path, previous={"llm": {"base_url": previous_url}})


def _ask_for_ollama_url(config: dict, config_path: str) -> bool:
    """Ask for another Ollama server URL, test it and optionally save it.

    Returns True when the new URL answers, so startup can continue with Ollama.
    """
    original_url = config.get("llm", {}).get("base_url", DEFAULT_OLLAMA_BASE_URL)
    current = DEFAULT_OLLAMA_BASE_URL
    if isinstance(original_url, str) and not any(delimiter in original_url for delimiter in "@?#"):
        current = original_url
    console.print(
        "[dim]Examples: http://127.0.0.1:11434 · http://192.168.1.50:11434 · "
        "http://host.docker.internal:11434[/dim]"
    )
    while True:
        entered = Prompt.ask("[cyan]Ollama server URL[/cyan]", default=current).strip()
        try:
            new_url = normalize_base_url(entered)
        except InvalidEndpoint:
            console.print("[yellow]Enter a valid HTTP(S) server address without a query or fragment.[/yellow]")
            continue

        if _check_ollama_connection({"base_url": new_url})["status"]:
            config.setdefault("llm", {})["base_url"] = new_url
            if not confirm("[cyan]Save this URL to config.json?[/cyan]") or not _save_ollama_url(
                new_url, config_path, original_url
            ):
                console.print("[dim]Using this URL for this session only.[/dim]")
            return True

        console.print(
            "[dim]Is Ollama running there and reachable from this machine? A remote server "
            "must listen on more than localhost (OLLAMA_HOST=0.0.0.0:11434).[/dim]"
        )
        if not confirm("[cyan]Try another URL?[/cyan]"):
            return False
        if "@" not in new_url:
            current = new_url


def _handle_unavailable_ollama(config: dict, config_path: str = "config.json") -> bool:
    """Warn that Ollama is down and ask the user what to do. May exit.

    Returns True if Ollama became reachable (the user entered a working URL).
    """
    # Suppress retry warnings from tenacity to avoid spam
    app_logger = logging.getLogger("crawllama")
    tenacity_logger = logging.getLogger("tenacity")
    previous_levels = (app_logger.level, tenacity_logger.level)
    tenacity_logger.setLevel(logging.ERROR)
    app_logger.setLevel(logging.ERROR)
    try:
        return _ask_about_unavailable_ollama(config, config_path)
    finally:
        # also when the user continues without an LLM: logging must not stay off
        app_logger.setLevel(previous_levels[0])
        tenacity_logger.setLevel(previous_levels[1])


def _ask_about_unavailable_ollama(config: dict, config_path: str) -> bool:
    """Show the "Ollama not reachable" panel and act on the user's choice."""

    console.print("\n" + _PANEL_RULE)
    console.print(Panel.fit(
        "[bold yellow]⚠️  LLM Provider Not Available[/bold yellow]\n\n"
        "[yellow]Check the configured Ollama address and server status.[/yellow]\n\n"
        "[bold cyan]Options:[/bold cyan]\n"
        "  [cyan]url[/cyan]    Ollama runs on another host, port, in Docker or WSL: enter its URL now\n"
        "  [cyan]cloud[/cyan]  Switch to a cloud provider (OpenAI, Anthropic, Groq; API key required)\n"
        "  [cyan]no[/cyan]     Continue without a working LLM\n"
        "  [cyan]exit[/cyan]   Quit, start Ollama ('ollama serve') and run CrawlLama again\n\n"
        f"[dim]Help: {OLLAMA_SETUP_DOCS}[/dim]",
        title="Warning",
        border_style="yellow"
    ))
    console.print(_PANEL_RULE + "\n")

    choice = Prompt.ask(
        "[cyan]What do you want to do?[/cyan]",
        choices=["url", "cloud", "no", "exit"],
        default="exit"
    )

    if choice == "url" and _ask_for_ollama_url(config, config_path):
        return True
    if choice == "cloud":
        _configure_provider_interactively(config)  # always exits
    elif choice == "exit":
        console.print("[yellow]Exiting...[/yellow]")
        sys.exit(0)

    console.print("\n[yellow]⚠️ Continuing without working LLM. Queries will fail until you configure a provider.[/yellow]")
    console.print("[dim]Type '/settings' to configure a provider later.[/dim]\n")
    return False


def _prompt_for_installed_model(config: dict, config_path: str, local_models: list[str]) -> None:
    """Let the user pick one of the locally installed Ollama models."""
    new_model = Prompt.ask(
        "[cyan]Select an installed model[/cyan]",
        choices=local_models,
        default=local_models[0],
    )
    previous = {"llm": dict(config.get("llm", {}))}
    config.setdefault("llm", {})["model"] = new_model
    console.print(f"[green][OK] Model changed to: {new_model}[/green]")

    if not confirm(f"[cyan]Save this choice to {config_path}?[/cyan]") or not save_config(
        {"llm": config["llm"]}, config_path, previous=previous
    ):
        console.print("[dim]Using the selection for this session only.[/dim]\n")


def _verify_ollama_model_installed(config: dict, config_path: str, models: list[str] | None = None) -> None:
    """
    Verify the selected Ollama model is actually installed.

    Ollama returns HTTP 404 ("model not found") from /api/generate at query
    time when the configured model was never pulled, which is confusing.
    Catch it here and let the user pick from the locally available models
    instead.
    """
    selected_model = config.get("llm", {}).get("model") or ""
    if not valid_model_name(selected_model):
        selected_model = ""
    if models is None:
        local_models, fetch_error = fetch_local_ollama_models(config)
        if fetch_error:
            console.print(f"[yellow]Could not check installed models. {fetch_error}[/yellow]")
            return
    else:
        local_models = models

    # Ollama lists "llama3.1" as "llama3.1:latest": compare with the default tag
    installed_tags = {with_default_tag(m) for m in local_models}
    if local_models and with_default_tag(selected_model) not in installed_tags:
        console.print("\n" + _PANEL_RULE)
        console.print(Panel.fit(
            "[bold yellow]⚠️  Selected Ollama model not installed[/bold yellow]\n\n"
            f"[yellow]Configured model:[/yellow] [bold]{selected_model or '(none)'}[/bold]\n"
            "[yellow]It is not available in Ollama, so queries would fail with a 404.[/yellow]\n\n"
            "[bold cyan]Installed models:[/bold cyan]\n  • " + "\n  • ".join(local_models)
            + f"\n\n[dim]To use the configured model instead, quit and run: ollama pull {selected_model}[/dim]",
            title="Model Selection",
            border_style="yellow",
        ))
        console.print(_PANEL_RULE)

        if sys.stdin.isatty():
            _prompt_for_installed_model(config, config_path, local_models)
        else:
            # Non-interactive (scripted) run: fall back to the first installed
            # model for this session so the query can still proceed.
            config.setdefault("llm", {})["model"] = local_models[0]
            console.print(
                f"[yellow]Non-interactive run: falling back to '{local_models[0]}' "
                "for this session.[/yellow]\n"
            )
    elif not local_models:
        console.print(Panel.fit(
            "[bold yellow]⚠️  No Ollama models installed[/bold yellow]\n\n"
            "[yellow]Pull one before querying, e.g.:[/yellow]\n"
            f"  [cyan]ollama pull {selected_model or DEFAULT_OLLAMA_MODEL}[/cyan]",
            title="Model Selection",
            border_style="yellow",
        ))


def clear_configured_cache(config: dict) -> None:
    """Clear the cache named in the config and report the result (``--clear-cache``)."""
    from core.cache import CacheManager

    count = CacheManager.from_config(config).clear()
    console.print(f"[green]Cache cleared: {count} files deleted[/green]")


def _clean_cache_on_startup(config: dict) -> None:
    """Clear cache on startup if configured; otherwise just remove expired entries."""
    from core.cache import CacheManager
    cache = CacheManager.from_config(config)

    if config.get("cache", {}).get("clear_on_startup", False):
        console.print("[cyan]Clearing cache on startup (configured)...[/cyan]")
        cleared_count = cache.clear()
        console.print(f"[green][OK] Cache cleared: {cleared_count} files deleted[/green]")
        return

    # Just clear expired entries
    console.print("[cyan]Clearing expired cache entries...[/cyan]")
    cleared_count = cache.clear_expired()
    if cleared_count > 0:
        console.print(f"[green][OK] Expired cache cleared: {cleared_count} files deleted[/green]")
    else:
        console.print("[dim]No expired cache entries found[/dim]")

