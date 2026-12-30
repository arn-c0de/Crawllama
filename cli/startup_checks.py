"""Environment and provider probes used by the CLI before agent startup."""
import os
import time
from pathlib import Path

from cli.errors import CrawllamaException
from cli.ollama import installed_models
from cli.providers import api_key_env_var, configured_provider
from cli.ui import console
from core.ollama_http import failure_message, retryable

_CHECK_OK = {"status": True, "error_msg": ""}

# Attempts of the startup connection check and the pause between them
_OLLAMA_CHECK_ATTEMPTS = 2
_OLLAMA_CHECK_RETRY_DELAY = 1


def _check_passed() -> dict:
    """Result of a passed startup check."""
    return dict(_CHECK_OK)


def _check_failed(message: str) -> dict:
    """Result of a failed startup check."""
    return {"status": False, "error_msg": message}


def _check_ollama_connection(llm_config: dict) -> dict:
    """Check the tags endpoint once, repeating only transient failures."""
    for attempt in range(_OLLAMA_CHECK_ATTEMPTS):
        try:
            models = installed_models(llm_config)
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
