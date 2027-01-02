"""The context length an installed Ollama model really supports.

Ollama silently lowers a larger ``num_ctx`` and then cuts off the start of a
long prompt. Knowing the limit lets the clients shorten prompts themselves and
keep the instructions and the question.
"""
import logging
import time
from contextlib import closing
from threading import Lock

from core.model_registry import DEFAULT_OLLAMA_BASE_URL

logger = logging.getLogger("crawllama")

_TIMEOUT = 2
_RETRY_AFTER = 30.0  # seconds until an unreachable server is asked again
_known: dict[tuple[str, str], int] = {}
_failed: dict[tuple[str, str], float] = {}
_lock = Lock()


def _read_limit(base_url: str, model: str) -> int | None:
    """Ask Ollama; None if the model does not report its context length."""
    from core.ollama_http import OllamaSession, check_status, json_object, normalize_base_url

    url = f"{normalize_base_url(base_url)}/api/show"
    with OllamaSession() as session, closing(session.post(url, json={"model": model}, timeout=_TIMEOUT)) as response:
        check_status(response)
        info = json_object(response).get("model_info")
    if not isinstance(info, dict):
        return None
    limit = info.get(f"{info.get('general.architecture')}.context_length")
    return limit if type(limit) is int and limit > 1 else None


def context_limit(base_url: str | None, model: str) -> int | None:
    """Longest context of *model* in tokens, or None if it cannot be found out. Never raises."""
    key = (base_url or DEFAULT_OLLAMA_BASE_URL, model)
    with _lock:
        if key in _known:
            return _known[key]
        if time.monotonic() < _failed.get(key, 0.0):
            return None
    try:
        limit = _read_limit(*key)
    except Exception as exc:  # noqa: BLE001 - without an answer the configured window is used
        logger.debug("Context length of %s unknown (%s)", model, type(exc).__name__)
        limit = None
    with _lock:
        if limit is None:
            _failed[key] = time.monotonic() + _RETRY_AFTER
        else:
            _known[key] = limit
    return limit


def supported_window(base_url: str | None, model: str, window: int) -> int:
    """*window*, lowered to what the model supports. 0 (model default) stays 0."""
    limit = context_limit(base_url, model) if window > 0 else None
    return window if limit is None else min(window, limit)
