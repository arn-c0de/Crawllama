"""HTTP behavior shared by Ollama startup, model management and generation."""
from collections.abc import Callable
from contextlib import closing
from typing import Any
from urllib.parse import urlsplit

import requests


class InvalidEndpoint(ValueError):
    """The configured server address cannot be used for Ollama API paths."""


def normalize_base_url(value: str) -> str:
    """Accept HTTP(S) servers, including reverse proxy prefixes and IPv6 hosts."""
    try:
        if isinstance(value, str) and value.isprintable() and not any(c.isspace() for c in value):
            parsed = urlsplit(value)
            if (parsed.scheme in ("http", "https") and parsed.hostname and parsed.port != 0
                    and "?" not in value and "#" not in value and "\\" not in value):
                return value.rstrip("/")
    except ValueError:
        # urlsplit and .port can report details from the original address.
        pass
    raise InvalidEndpoint("Invalid Ollama base_url. Expected an HTTP(S) server address")


def retryable(error: BaseException) -> bool:
    """Retry transient transport failures and selected HTTP statuses only."""
    if isinstance(error, requests.HTTPError):
        return error.response is not None and error.response.status_code in {408, 429, 500, 502, 503, 504}
    if isinstance(error, requests.exceptions.SSLError):
        return False
    return isinstance(
        error, (requests.ConnectionError, requests.Timeout, requests.exceptions.ChunkedEncodingError, ConnectionError)
    )


def failure_message(error: Exception) -> str:
    """Provide an actionable reason without printing URLs or server-supplied text."""
    if isinstance(error, InvalidEndpoint):
        return "Invalid Ollama server address"
    if isinstance(error, requests.HTTPError) and error.response is not None:
        return f"Ollama returned HTTP {error.response.status_code}"
    if isinstance(error, requests.exceptions.SSLError):
        return "Could not establish a secure connection to Ollama"
    if isinstance(error, requests.Timeout):
        return "Ollama request timed out"
    if isinstance(error, ValueError):
        return "Ollama returned an invalid response"
    return "Could not reach Ollama"


def json_object(response: requests.Response) -> dict[str, Any]:
    """Decode a response whose HTTP status has already been checked."""
    try:
        result = response.json()
    except (ValueError, RecursionError):
        raise ValueError("Invalid Ollama JSON reply") from None
    if not isinstance(result, dict):
        raise ValueError("Expected an Ollama JSON object")
    return result


def unload_model(post: Callable[..., requests.Response], base_url: str, model: str, timeout: float) -> None:
    """Unload through either a pooled session or a one-off CLI request."""
    with closing(post(
        f"{base_url}/api/generate", json={"model": model, "keep_alive": 0}, timeout=timeout
    )) as response:
        response.raise_for_status()
        if response.status_code == 204:
            return
        reply = json_object(response)
        if reply.get("error") or reply.get("done") is not True:
            raise ValueError("Ollama did not confirm the unload")
