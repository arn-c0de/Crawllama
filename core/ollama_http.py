"""HTTP behavior shared by Ollama startup, model management and generation."""
import os
from collections.abc import Callable, Iterator
from contextlib import closing
from io import BytesIO
from typing import Any
from urllib.parse import urlsplit

import requests

from core.prompt_budget import redact_message_urls
from utils import tor_mode
from utils.http_response import NoRedirectSession, read_response_body
from utils.sanitize import redact_urls_in_text
from utils.units import BYTES_PER_MB
from utils.validators import is_loopback_host

_REPLY_LIMIT = 16 * BYTES_PER_MB
_READ_CHUNK_SIZE = 8192


def _require_verified_transport(url: str, verify: bool | str | None) -> None:
    if os.getenv("SECURITY_STRICT_MODE", "false").lower() != "true":
        return
    target = urlsplit(url)
    if target.scheme == "https":
        if not verify:
            raise requests.exceptions.SSLError("Ollama HTTPS requires certificate verification in strict mode")
        return
    if target.scheme == "http" and is_loopback_host(target.hostname or ""):
        return
    raise requests.exceptions.SSLError("Remote Ollama requires verified HTTPS in strict mode")


def _redact_ollama_payload(payload: dict[str, Any]) -> dict[str, Any]:
    result = payload.copy()
    for key in ("prompt", "system", "input"):
        if isinstance(value := payload.get(key), str):
            result[key] = redact_urls_in_text(value, for_sharing=True)
    if isinstance(messages := payload.get("messages"), list):
        result["messages"] = [redact_message_urls(message) for message in messages]
    if isinstance(inputs := payload.get("input"), list):
        result["input"] = [
            redact_urls_in_text(value, for_sharing=True) if isinstance(value, str) else value for value in inputs
        ]
    return result


class OllamaSession(NoRedirectSession):
    """Keep prompts and credentials at the configured Ollama endpoint."""

    def request(self, method, url, *args, **kwargs):
        payload = kwargs.get("json")
        if isinstance(payload, dict) and (
            not is_loopback_host(urlsplit(url).hostname or "")
            or str(payload.get("model", "")).lower().endswith((":cloud", "-cloud"))
        ):
            kwargs["json"] = _redact_ollama_payload(payload)
        return super().request(method, url, *args, **kwargs)

    def merge_environment_settings(self, url, proxies, stream, verify, cert):
        settings = super().merge_environment_settings(url, proxies, stream, verify, cert)
        if tor_mode.is_local_bypass_host(urlsplit(url).hostname or ""):
            settings["proxies"] = {}
        return settings

    def send(self, request: requests.PreparedRequest, **kwargs: Any) -> requests.Response:
        _require_verified_transport(request.url or "", kwargs.get("verify", self.verify))
        streaming = kwargs.pop("stream", False)
        kwargs["allow_redirects"] = False
        response = super().send(request, stream=True, **kwargs)
        if not streaming and 200 <= response.status_code < 300:
            try:
                response._content = read_response_body(
                    response, _REPLY_LIMIT, ValueError("Ollama response exceeds size limit")
                )
            except BaseException:
                response.close()
                raise
        return response


def check_status(response: requests.Response) -> None:
    """Treat redirects as errors without exposing the server's Location header."""
    response.raise_for_status()
    if response.status_code in range(300, 400):
        raise requests.HTTPError("Ollama returned a redirect", response=response)


def iter_reply_lines(response: requests.Response) -> Iterator[bytes]:
    """Split bounded, decoded NDJSON bytes without buffering unbounded lines."""
    received = 0
    with BytesIO() as pending:
        for chunk in response.iter_content(chunk_size=_READ_CHUNK_SIZE):
            received += len(chunk)
            if received > _REPLY_LIMIT:
                raise ValueError("Ollama stream exceeds size limit")
            *complete, tail = chunk.split(b"\n")
            for line in complete:
                pending.write(line)
                yield pending.getvalue()
                pending.seek(0)
                pending.truncate()
            pending.write(tail)
        if pending.tell():
            yield pending.getvalue()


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


def reply_context_limit(info: dict[str, Any]) -> int | None:
    """Context length the weights were trained for, out of an ``/api/show`` reply."""
    details = info.get("model_info")
    if not isinstance(details, dict):
        return None
    limit = details.get(f"{details.get('general.architecture')}.context_length")
    return limit if type(limit) is int and limit > 1 else None


def model_context_limit(base_url: str, model: str, timeout: float = 3) -> int | None:
    """Largest usable context window of an installed model, None if Ollama does not tell.

    Ollama accepts a larger ``num_ctx`` without an error and then silently cuts
    the prompt to this size.
    """
    try:
        with OllamaSession() as session, closing(session.post(
            f"{normalize_base_url(base_url)}/api/show", json={"model": model}, timeout=timeout
        )) as response:
            check_status(response)
            return reply_context_limit(json_object(response))
    except (requests.RequestException, ValueError):
        return None


def unload_model(post: Callable[..., requests.Response], base_url: str, model: str, timeout: float) -> None:
    """Unload through either a pooled session or a one-off CLI request."""
    with closing(post(
        f"{base_url}/api/generate", json={"model": model, "keep_alive": 0}, timeout=timeout
    )) as response:
        check_status(response)
        if response.status_code == 204:
            return
        reply = json_object(response)
        if reply.get("error") or reply.get("done") is not True:
            raise ValueError("Ollama did not confirm the unload")
