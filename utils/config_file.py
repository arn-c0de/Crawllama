"""Shared JSON configuration reader and cooperative read-modify-write lock."""
import json
import math
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any, TextIO

from filelock import FileLock, Timeout

from utils.private_files import FileRevision, RevisionConflict, file_revision, read_private_json


class ConfigConflict(RevisionConflict):
    """A different writer owns or has replaced the configuration."""


def _check_sections(data: dict) -> None:
    for key in ("llm", "paths", "cache", "search", "osint", "memory", "rag", "logging", "security", "context_limits"):
        if key in data and not isinstance(data[key], dict):
            raise ValueError(f"{key} must be a configuration object")


def read_config_snapshot(path: str | Path) -> tuple[dict, FileRevision]:
    """Read unambiguous UTF-8 JSON and the revision of the opened file."""
    try:
        data, revision = read_private_json(path, strict=True)
    except RevisionConflict as exc:
        raise ConfigConflict("Configuration changed during read") from exc
    if not isinstance(data, dict):
        raise ValueError("Configuration must be a JSON object")
    _check_sections(data)
    return data, revision


def read_config(path: str | Path) -> dict:
    return read_config_snapshot(path)[0]


@contextmanager
def locked_config(path: str | Path) -> Iterator[Path]:
    """Lock a stable sidecar across CLI and API processes, including through rename."""
    target = Path(path).resolve()
    lock = FileLock(f"{target}.lock", timeout=5)
    try:
        lock.acquire()
    except Timeout as exc:
        raise ConfigConflict("Configuration is busy. Retry the edit.") from exc
    try:
        yield target
    finally:
        lock.release()


def stage_config(stream: TextIO, data: dict, path: Path, expected: FileRevision | None) -> None:
    """Check for outside edits after serializing and before the atomic rename."""
    if not isinstance(data, dict):
        raise ValueError("Configuration must be a JSON object")
    _check_sections(data)
    json.dump(data, stream, indent=2, ensure_ascii=False, allow_nan=False)
    stream.flush()
    if file_revision(path) != expected:
        raise ConfigConflict("Configuration changed during save. Reload before editing.")


def same_setting(left: Any, right: Any) -> bool:
    """JSON equality that keeps booleans distinct from the numbers 0 and 1."""
    if type(left) is not type(right):
        return False
    if isinstance(left, dict):
        return left.keys() == right.keys() and all(same_setting(v, right[k]) for k, v in left.items())
    if isinstance(left, list):
        return len(left) == len(right) and all(same_setting(a, b) for a, b in zip(left, right, strict=True))
    return left == right


_MISSING = object()


def merge_setting(
    current: dict, previous: dict, key: str, value: Any, *, allow_create: bool,
) -> None:
    """Merge a single field, treating an absent JSON key as distinct from null.

    The CLI can add or recreate keys. API patches require an existing key.
    Both accept an identical concurrent edit and reject a different one.
    """
    stored = current.get(key, _MISSING)
    if stored is _MISSING:
        if not allow_create:
            raise ConfigConflict("Setting removed on host")
    elif not same_setting(stored, previous.get(key, _MISSING)) and not same_setting(stored, value):
        raise ConfigConflict("Setting changed on disk. Reload before editing.")
    current[key] = value


# Only fields with a well-defined numeric contract. Provider-specific options
# and older, unchanged settings are left alone during partial updates.
_POSITIVE_INTEGERS = {
    ("llm", "max_tokens"), ("search", "max_results"), ("search", "session_max_results"),
    ("search", "context_max_results"), ("search", "max_snippet_chars"),
    ("memory", "max_entries"), ("rag", "chunk_size"), ("rag", "top_k"),
}
_NONNEGATIVE_INTEGERS = {
    ("llm", "context_window"), ("llm", "max_requests_per_minute"), ("rag", "chunk_overlap"),
}


def validate_setting(category: str, key: str, value: Any) -> None:
    """Check individual edits without revalidating unrelated local extensions."""
    field = category, key
    if isinstance(value, float) and not math.isfinite(value):
        raise ValueError("Expected a finite number")
    if field in _POSITIVE_INTEGERS and (type(value) is not int or value < 1):
        raise ValueError("Expected a positive integer")
    if field in _NONNEGATIVE_INTEGERS and (type(value) is not int or value < 0):
        raise ValueError("Expected a non-negative integer")
    if field == ("llm", "context_window") and value == 1:
        raise ValueError("The context window needs space for input and output")
    if field == ("llm", "base_url"):
        from core.ollama_http import normalize_base_url
        normalize_base_url(value)
    if field in {("search", "provider"), ("search", "fallback_providers")}:
        from tools.search_options import DEFAULT_PROVIDERS, provider_order
        if key == "provider":
            provider_order(value, ())
        else:
            provider_order(DEFAULT_PROVIDERS[0], value)
    if field == ("rag", "top_k"):
        from tools.rag_search import MAX_TOP_K
        if value > MAX_TOP_K:
            raise ValueError("Too many retrieval results")
    if field in {("llm", "timeout"), ("search", "timeout"), ("memory", "max_file_size_mb")}:
        if type(value) not in (int, float) or value <= 0:
            raise ValueError("Expected a positive number")
    if field in {("cache", "max_size_mb"), ("cache", "ttl_hours"), ("llm", "temperature")}:
        if type(value) not in (int, float) or value < 0:
            raise ValueError("Expected a non-negative number")
    if field in {("llm", "model"), ("llm", "provider")}:
        if not isinstance(value, str) or not value.strip() or not value.isprintable():
            raise ValueError("Expected a non-empty name")
