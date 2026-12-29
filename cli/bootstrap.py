"""Startup bootstrap for the CLI: config loading, provider setup, env checks."""
import json
import logging
import os
import sys
import time
from contextlib import closing
from copy import deepcopy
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
    valid_model_name,
)
from cli.ui import confirm, console
from core.ollama_http import InvalidEndpoint, failure_message, json_object, normalize_base_url, retryable, unload_model
from utils.config_file import (
    ConfigConflict,
    locked_config,
    read_config,
    read_config_snapshot,
    same_setting,
    stage_config,
    validate_setting,
)
from utils.logger import Logger
from utils.private_files import file_revision, private_file_writer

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
    """Fetch one complete JSON object and always release its connection."""
    import requests

    with closing(requests.get(f"{base_url}{path}", timeout=timeout)) as response:
        response.raise_for_status()
        return json_object(response)


def _ollama_model_names(payload: dict, *, include_aliases: bool = False) -> list[str]:
    """Collect names from the tags or running-models endpoint in server order."""
    if not isinstance(payload, dict):
        raise ValueError("Expected an Ollama model list")
    rows = payload.get("models")
    if payload.get("error") or not isinstance(rows, list):
        raise ValueError("Invalid Ollama model list")
    names = {}
    for row in rows:
        if not isinstance(row, dict):
            continue
        for key in ("name", "model"):
            value = row.get(key)
            if isinstance(value, str) and valid_model_name(value.strip()):
                names[value.strip()] = None
                if not include_aliases:
                    break
    if rows and not names:
        raise ValueError("Ollama returned no usable model names")
    return list(names)


def fetch_local_ollama_models(config: dict) -> tuple[list[str], str]:
    """Fetch locally downloaded Ollama models from Ollama API."""
    try:
        base_url = ollama_base_url(config.get("llm", {}))
        payload = _ollama_get_json(base_url, "/api/tags", _OLLAMA_LIST_TIMEOUT)
        return _ollama_model_names(payload), ""
    except Exception as e:
        return [], failure_message(e)


def _with_default_tag(model: str) -> str:
    """Ollama lists "llama3.1" as "llama3.1:latest"."""
    return model if ":" in model.rsplit("/", 1)[-1] else f"{model}:latest"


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

    model = llm_config.get("model")
    if not isinstance(model, str) or not valid_model_name(model.strip()):
        raise CrawllamaException("No model set in llm.model, nothing to unload", 1)

    model = model.strip()
    try:
        base_url = ollama_base_url(llm_config)
        running = _ollama_get_json(base_url, "/api/ps", _OLLAMA_STATUS_TIMEOUT)
        loaded = {_with_default_tag(name) for name in _ollama_model_names(running, include_aliases=True)}
    except Exception as e:
        raise CrawllamaException(failure_message(e), 1) from None

    if _with_default_tag(model) not in loaded:
        console.print(f"[green][OK] Model '{model}' is not loaded, nothing to unload.[/green]")
        others = sorted(loaded)
        if others:
            console.print(f"[dim]Other loaded models: {', '.join(others)}[/dim]")
        return

    try:
        unload_model(requests.post, base_url, model, _OLLAMA_UNLOAD_TIMEOUT)
    except Exception as e:
        raise CrawllamaException(
            f"Could not unload '{model}'. {failure_message(e)}", 1
        ) from None
    console.print(f"[green][OK] Unloaded '{model}' from memory (Ollama keeps running).[/green]")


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


def _record_model_choice(config: dict) -> None:
    override = _session["model_override"]
    if override and config.get("llm", {}).get("model") != override:
        _session["override_cleared"] = True


def config_for_saving(config: dict) -> dict:
    """Preserve the file model when exporting an already accepted session config."""
    _record_model_choice(config)
    if not _session["model_override"] or model_override_cleared():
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
        override = (
            section == "llm." and key == "model" and _session.get("model_override")
            and not model_override_cleared() and previous.get(key) == _session["model_override"]
        )
        if key in previous and key in stored and not override:
            if not same_setting(stored[key], previous[key]) and not same_setting(stored[key], value):
                raise ConfigConflict("Setting changed on disk. Reload before editing.")
        stored[key] = value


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

    if previous is not None and config.get("llm", {}).get("model") != previous.get("llm", {}).get("model"):
        _record_model_choice(config)
    console.print(f"[green][OK] Configuration saved: {config_path}[/green]")
    return True


# ---------------------------------------------------------------------------
# Startup checks
# ---------------------------------------------------------------------------

OLLAMA_SETUP_DOCS = "docs/getting-started/INSTALLATION.md#8-ollama-on-another-host-port-docker-or-wsl"


def _check_ollama_connection(llm_config: dict) -> dict:
    """Check the tags endpoint once, repeating only transient failures."""
    for attempt in range(_OLLAMA_CHECK_ATTEMPTS):
        try:
            base_url = ollama_base_url(llm_config)
            payload = _ollama_get_json(base_url, "/api/tags", _OLLAMA_STATUS_TIMEOUT)
            models = _ollama_model_names(payload)
        except Exception as exc:
            if retryable(exc) and attempt + 1 < _OLLAMA_CHECK_ATTEMPTS:
                time.sleep(_OLLAMA_CHECK_RETRY_DELAY)
                continue
            message = failure_message(exc)
            console.print(f"[yellow][!] {message}[/yellow]")
            return _check_failed(message)
        console.print("[green][OK] Ollama connection successful[/green]")
        return {**_check_passed(), "models": models}
    return _check_failed("Could not reach Ollama")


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
    previous = deepcopy(config)
    original_max_tokens = config.get("llm", {}).get("max_tokens")
    config = adjust_config_for_provider(config)

    # Save config if max_tokens was adjusted
    if config.get("llm", {}).get("max_tokens") != original_max_tokens:
        save_config(config, config_path, previous=previous)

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

