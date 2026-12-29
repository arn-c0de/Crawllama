"""Startup bootstrap for the CLI: config loading, provider setup, env checks."""
import json
import logging
import os
import sys
import time
from pathlib import Path

from rich.panel import Panel
from rich.prompt import Prompt

from cli.errors import CrawllamaException
from cli.providers import (
    DEFAULT_OLLAMA_BASE_URL,
    DEFAULT_OLLAMA_MODEL,
    PROVIDER_NAMES,
    PROVIDERS,
    SUGGESTED_OLLAMA_MODELS,
    api_key_env_var,
    configured_provider,
    needs_api_key,
    ollama_base_url,
    print_provider_overview,
)
from cli.ui import confirm, console
from utils.logger import Logger
from utils.private_files import private_file_writer

logger = logging.getLogger(__name__)

# llm.max_tokens defaults; a value on the wrong side marks a provider switch
DEFAULT_OLLAMA_TOKENS = 16000
DEFAULT_CLOUD_TOKENS = 2048

# Token/context limits applied when the provider type (local vs cloud) changes
_OLLAMA_LIMITS = {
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
_CLOUD_LIMITS = {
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

_CHECK_OK = {"status": True, "error_msg": ""}

# Timeouts (seconds) for requests to the local Ollama server
_OLLAMA_LIST_TIMEOUT = 3
_OLLAMA_STATUS_TIMEOUT = 5
_OLLAMA_UNLOAD_TIMEOUT = 30
# Attempts of the startup connection check and the pause between them
_OLLAMA_CHECK_ATTEMPTS = 2
_OLLAMA_CHECK_RETRY_DELAY = 1

# Longest error excerpt shown in the model hints
_ERROR_PREVIEW_CHARS = 120
_PANEL_RULE = "=" * 70


def _check_passed() -> dict:
    """Result of a passed startup check."""
    return dict(_CHECK_OK)


def _check_failed(message: str) -> dict:
    """Result of a failed startup check."""
    return {"status": False, "error_msg": message}


def _ollama_get_json(base_url: str, path: str, timeout: float) -> dict:
    """GET an Ollama API path and return its JSON body ({} when empty)."""
    import requests

    response = requests.get(f"{base_url}{path}", timeout=timeout)
    response.raise_for_status()
    return response.json() if response.content else {}


def fetch_local_ollama_models(config: dict) -> tuple[list[str], str]:
    """Fetch locally downloaded Ollama models from Ollama API."""
    base_url = ollama_base_url(config.get("llm", {}))

    try:
        payload = _ollama_get_json(base_url, "/api/tags", _OLLAMA_LIST_TIMEOUT)
        names = (str(model.get("name", "")).strip() for model in payload.get("models", []))

        # Deduplicate while preserving order
        return list(dict.fromkeys(name for name in names if name)), ""
    except Exception as e:
        return [], str(e)


def _with_default_tag(model: str) -> str:
    """Ollama lists "llama3.1" as "llama3.1:latest"."""
    return model if ":" in model else f"{model}:latest"


def stop_ollama_model(config: dict) -> None:
    """Unload the configured Ollama model from RAM/VRAM now (``--stop``).

    Ollama keeps a model loaded for ``keep_alive`` after the last request;
    this frees the memory right away. Ollama itself keeps running.
    Raises CrawllamaException when Ollama cannot be reached or refuses.
    """
    import requests

    llm_config = config.get("llm", {})
    if configured_provider(config) != "ollama":
        console.print(
            f"[yellow]--stop only applies to Ollama; the provider is "
            f"'{llm_config.get('provider')}'. Nothing to unload.[/yellow]"
        )
        return

    base_url = ollama_base_url(llm_config)
    model = str(llm_config.get("model", "")).strip()
    if not model:
        raise CrawllamaException("No model set in llm.model, nothing to unload", 1)

    try:
        running = _ollama_get_json(base_url, "/api/ps", _OLLAMA_STATUS_TIMEOUT).get("models", [])
    except Exception as e:
        raise CrawllamaException(
            f"Ollama is not reachable at {base_url} ({type(e).__name__})", 1
        ) from None

    loaded = {
        _with_default_tag(str(entry.get(key, "")))
        for entry in running for key in ("name", "model") if entry.get(key)
    }
    if _with_default_tag(model) not in loaded:
        console.print(f"[green][OK] Model '{model}' is not loaded, nothing to unload.[/green]")
        others = sorted(loaded - {_with_default_tag(model)})
        if others:
            console.print(f"[dim]Other loaded models: {', '.join(others)}[/dim]")
        return

    try:
        requests.post(
            f"{base_url}/api/generate",
            json={"model": model, "keep_alive": 0},
            timeout=_OLLAMA_UNLOAD_TIMEOUT,
        ).raise_for_status()
    except Exception as e:
        raise CrawllamaException(
            f"Could not unload '{model}' ({type(e).__name__})", 1
        ) from None
    console.print(f"[green][OK] Unloaded '{model}' from memory (Ollama keeps running).[/green]")


def load_config(config_path: str = "config.json") -> dict:
    """Load configuration from JSON file."""
    try:
        with open(config_path, encoding="utf-8") as f:
            return json.load(f)
    except FileNotFoundError:
        raise CrawllamaException(f"Config file not found: {config_path}", 1) from None
    except json.JSONDecodeError as e:
        raise CrawllamaException(f"Invalid JSON in config file: {e}", 1) from e


def adjust_config_for_provider(config: dict) -> dict:
    """
    Automatically adjust token limits based on LLM provider.

    Local models (Ollama): High limits (16000+ tokens, large context)
    Cloud APIs (OpenAI, Anthropic, Groq): Lower limits (4096 tokens, smaller context)

    Note: Adjusts if max_tokens doesn't match the provider's expected default.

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
        needs_adjustment = current_max_tokens is None or current_max_tokens == DEFAULT_CLOUD_TOKENS
    else:
        # For cloud providers, if max_tokens is too high (ollama default), adjust it
        limits = _CLOUD_LIMITS
        needs_adjustment = current_max_tokens is None or current_max_tokens == DEFAULT_OLLAMA_TOKENS

    if needs_adjustment:
        config.setdefault("llm", {})["max_tokens"] = limits["max_tokens"]
        config.setdefault("security", {})["max_context_length"] = limits["max_context_length"]
        config["context_limits"] = dict(limits["context_limits"])

    return config


# What the running CLI session was started with, set once by main():
# the --config path and the --model override (session-only, never saved).
_session: dict = {"config_path": "config.json", "model_override": None, "override_cleared": False}


def set_session_config(config_path: str, model_override: str | None = None) -> None:
    """Remember the active config file and the --model override of this session."""
    _session.update(config_path=config_path, model_override=model_override or None, override_cleared=False)


def active_config_path() -> str:
    """The config file this session was started with (``--config``)."""
    return _session["config_path"]


def model_override_cleared() -> bool:
    """True once the user picked another model in the session (/model, /settings)."""
    return _session["override_cleared"]


def config_for_saving(config: dict) -> dict:
    """The in-memory *config* as it should be written to the config file.

    The --model override is session-only: while it is still in effect the
    model stored in the file is kept. A different model in *config* means the
    user changed it on purpose, which ends the override.
    """
    override = _session["model_override"]
    if not override or _session["override_cleared"]:
        return config
    if config.get("llm", {}).get("model") != override:
        _session["override_cleared"] = True
        return config
    try:
        with open(active_config_path(), encoding="utf-8") as f:
            file_model = json.load(f).get("llm", {}).get("model")
    except (OSError, ValueError, AttributeError):
        return config
    if not file_model:
        return config
    out = dict(config)
    out["llm"] = {**config.get("llm", {}), "model": file_model}
    return out


def save_config(config: dict, config_path: str = "config.json"):
    """
    Save configuration to JSON file.

    Args:
        config: Configuration dictionary
        config_path: Path to config file
    """
    try:
        # Atomic write (tmp + rename): a crash mid-write cannot truncate the
        # existing config file.
        with private_file_writer(config_path) as f:
            json.dump(config, f, indent=2, ensure_ascii=False)
        console.print(f"[green][OK] Configuration saved: {config_path}[/green]")
        return True
    except Exception as e:
        console.print(f"[red][X] Error saving: {e}[/red]")
        return False


# ---------------------------------------------------------------------------
# Startup checks
# ---------------------------------------------------------------------------

OLLAMA_SETUP_DOCS = "docs/getting-started/INSTALLATION.md#8-ollama-on-another-host-port-docker-or-wsl"


def _check_ollama_connection(llm_config: dict) -> dict:
    """Check Ollama connection with a quick check (2 attempts, 5 second timeout)."""
    import requests
    base_url = ollama_base_url(llm_config)

    last_error = None
    # Try twice with a short delay between attempts
    for attempt in range(_OLLAMA_CHECK_ATTEMPTS):
        try:
            response = requests.get(f"{base_url}/api/tags", timeout=_OLLAMA_STATUS_TIMEOUT)
            response.raise_for_status()
            console.print("[green][OK] Ollama connection successful[/green]")
            return _check_passed()
        except Exception as e:
            last_error = e
            if attempt < _OLLAMA_CHECK_ATTEMPTS - 1:
                # Wait a bit before the next attempt
                time.sleep(_OLLAMA_CHECK_RETRY_DELAY)

    msg = "Ollama is not running or not accessible"
    console.print(f"[yellow][!] {msg}[/yellow]")
    console.print(f"[dim]Attempted URL: {base_url}/api/tags[/dim]")
    if last_error:
        console.print(f"[dim]Error: {type(last_error).__name__}: {str(last_error)[:100]}[/dim]")
    return _check_failed(msg)


def _check_cloud_api_key(provider: str) -> dict:
    """For cloud providers, just check if the API key is set."""
    key_name = api_key_env_var(provider)
    if os.getenv(key_name):
        console.print(f"[green][OK] {provider.title()} API key configured[/green]")
        return _check_passed()

    msg = f"{provider.title()} API key not found. Please set {key_name} in .env file"
    console.print(f"[yellow][!] {msg}[/yellow]")
    return _check_failed(msg)


def _check_directories(config: dict) -> dict:
    """Create the data directories from config and report failures."""
    paths_config = config.get("paths", {})
    directories = [
        paths_config.get("cache_dir", "data/cache"),
        paths_config.get("embeddings_dir", "data/embeddings"),
        paths_config.get("logs_dir", "logs")
    ]
    dir_errors = []
    for directory in directories:
        try:
            Path(directory).mkdir(parents=True, exist_ok=True)
        except Exception as e:
            dir_errors.append(f"{directory}: {e}")

    if dir_errors:
        console.print(f"[red][X] Directory initialization failed: {dir_errors}[/red]")
        return _check_failed("; ".join(dir_errors))

    console.print("[green][OK] Directories initialized[/green]")
    return _check_passed()


def _check_proxies() -> dict:
    """Validate proxies if configured."""
    from utils.proxy_validator import ProxyValidator
    from utils.tor_mode import get_tor_config, is_tor_enabled

    if is_tor_enabled():
        # Tor mode already verified the circuit on startup; the regular proxy
        # validation would only report its own SOCKS settings back.
        console.print(f"[green][OK] Tor mode active ({get_tor_config().proxy_url})[/green]")
        return _check_passed()

    proxy_validator = ProxyValidator.load_from_env()

    if not proxy_validator.is_configured():
        console.print("[dim]No proxy configured (direct connection)[/dim]")
        return _check_passed()

    console.print("[cyan]Validating proxy configuration...[/cyan]")
    proxy_results = proxy_validator.validate_proxies()
    if all(proxy_results.values()):
        console.print("[green][OK] Proxy configuration valid[/green]")
        return _check_passed()

    msg = "Some proxies failed validation (will proceed without proxy)"
    console.print(f"[yellow]⚠ {msg}[/yellow]")
    return _check_failed(msg)


def _initialize_tor_mode_or_exit(config: dict) -> None:
    """Activate and verify Tor mode if enabled; abort startup on failure."""
    from utils.tor_mode import TorError, initialize_tor_mode

    try:
        tor_config = initialize_tor_mode(config)
    except TorError as e:
        raise CrawllamaException(f"Tor mode startup failed: {e}", 1) from e

    if tor_config.enabled:
        console.print(
            f"[green][OK] Tor mode active — all web traffic is routed via {tor_config.proxy_url}[/green]"
        )


def startup_check(config: dict) -> dict:
    """
    Perform startup health checks.

    Args:
        config: Configuration dictionary

    Returns:
        Dict with component status and error messages
    """
    console.print("[cyan]Performing startup checks...[/cyan]")
    results = {}

    # Check LLM connection based on provider
    llm_config = config.get("llm", {})
    provider = configured_provider(config)
    if provider == "ollama":
        results["ollama"] = _check_ollama_connection(llm_config)
    else:
        results[provider] = _check_cloud_api_key(provider)

    results["directories"] = _check_directories(config)
    results["proxy"] = _check_proxies()
    return results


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


def _load_and_adjust_config(config_path: str) -> dict:
    """Load the config and auto-adjust token limits based on the provider."""
    config = load_config(config_path)

    # Automatically adjust token limits based on provider (local vs cloud)
    original_max_tokens = config.get("llm", {}).get("max_tokens")
    config = adjust_config_for_provider(config)

    # Save config if max_tokens was adjusted
    if config.get("llm", {}).get("max_tokens") != original_max_tokens:
        save_config(config, config_path)

    return config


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
        save_config(config, active_config_path())
        console.print("[green][OK] Settings saved! Please restart the application.[/green]")
    else:
        console.print("[yellow]Settings not saved. Application will exit.[/yellow]")
    sys.exit(0)


def _save_ollama_url(base_url: str, config_path: str) -> None:
    """Write only llm.base_url to the config file.

    The in-memory config carries runtime adjustments (provider token limits,
    --model override) that must not end up in config.json.
    """
    try:
        file_config = load_config(config_path)
    except CrawllamaException as e:
        console.print(f"[red][X] Could not update {config_path}: {e}[/red]")
        return
    file_config.setdefault("llm", {})["base_url"] = base_url
    save_config(file_config, config_path)


def _ask_for_ollama_url(config: dict, config_path: str) -> bool:
    """Ask for another Ollama server URL, test it and optionally save it.

    Returns True when the new URL answers, so startup can continue with Ollama.
    """
    current = config.get("llm", {}).get("base_url", DEFAULT_OLLAMA_BASE_URL)
    console.print(
        "[dim]Examples: http://127.0.0.1:11434 · http://192.168.1.50:11434 · "
        "http://host.docker.internal:11434[/dim]"
    )
    while True:
        new_url = Prompt.ask("[cyan]Ollama server URL[/cyan]", default=current).strip().rstrip("/")
        if not new_url.startswith(("http://", "https://")):
            console.print("[yellow]The URL must start with http:// or https://[/yellow]")
            continue

        if _check_ollama_connection({"base_url": new_url})["status"]:
            config.setdefault("llm", {})["base_url"] = new_url
            if confirm("[cyan]Save this URL to config.json?[/cyan]"):
                _save_ollama_url(new_url, config_path)
            else:
                console.print("[dim]Using this URL for this session only.[/dim]")
            return True

        console.print(
            "[dim]Is Ollama running there and reachable from this machine? A remote server "
            "must listen on more than localhost (OLLAMA_HOST=0.0.0.0:11434).[/dim]"
        )
        if not confirm("[cyan]Try another URL?[/cyan]"):
            return False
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
        f"[yellow]Ollama is not reachable at[/yellow] [bold]{config.get('llm', {}).get('base_url', DEFAULT_OLLAMA_BASE_URL)}[/bold]\n\n"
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
    config["llm"]["model"] = new_model
    console.print(f"[green][OK] Model changed to: {new_model}[/green]")

    if confirm("[cyan]Save this choice to config.json?[/cyan]"):
        save_config(config, config_path)
        console.print("[green][OK] Saved to config.json[/green]\n")
    else:
        console.print("[dim]Using the selection for this session only.[/dim]\n")


def _verify_ollama_model_installed(config: dict, config_path: str) -> None:
    """
    Verify the selected Ollama model is actually installed.

    Ollama returns HTTP 404 ("model not found") from /api/generate at query
    time when the configured model was never pulled, which is confusing.
    Catch it here and let the user pick from the locally available models
    instead.
    """
    selected_model = config.get("llm", {}).get("model", "")
    local_models, fetch_error = fetch_local_ollama_models(config)

    # Ollama lists "llama3.1" as "llama3.1:latest": compare with the default tag
    installed_tags = {_with_default_tag(m) for m in local_models}
    if local_models and _with_default_tag(selected_model) not in installed_tags:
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
            config["llm"]["model"] = local_models[0]
            console.print(
                f"[yellow]Non-interactive run: falling back to '{local_models[0]}' "
                "for this session.[/yellow]\n"
            )
    elif not local_models:
        console.print(Panel.fit(
            "[bold yellow]⚠️  No Ollama models installed[/bold yellow]\n\n"
            "[yellow]Pull one before querying, e.g.:[/yellow]\n"
            f"  [cyan]ollama pull {selected_model or DEFAULT_OLLAMA_MODEL}[/cyan]"
            + (f"\n\n[dim]Note: {fetch_error[:_ERROR_PREVIEW_CHARS]}[/dim]" if fetch_error else ""),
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

