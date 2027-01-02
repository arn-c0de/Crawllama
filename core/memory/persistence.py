"""Atomic persistence and version checks for memory stores."""

import os
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from functools import wraps
from pathlib import Path
from typing import Any, Concatenate, ParamSpec, TypeVar
from uuid import uuid4

from utils.logger import Logger
from utils.private_files import (
    FileRevision,
    RevisionConflict,
    read_private_json,
    regular_file_revision,
    write_private_json,
)

from ._host import StoreHost
from .constants import CATEGORIES, now_iso
from .validation import validate_memory_data

logger = Logger.get(__name__)

MEMORY_WRITE_DENIED = "Changing memory requires write access and a valid CSRF token for API queries."
_memory_writes = ContextVar("memory_writes", default=True)


@contextmanager
def memory_write_policy(allowed: bool) -> Iterator[None]:
    """Constrain writes for the current request and its worker threads."""
    token = _memory_writes.set(_memory_writes.get() and allowed)
    try:
        yield
    finally:
        _memory_writes.reset(token)


def memory_writes_allowed() -> bool:
    return _memory_writes.get()


_P = ParamSpec("_P")
_R = TypeVar("_R")
_Store = TypeVar("_Store", bound=StoreHost)


def serialized_update(
    method: Callable[Concatenate[_Store, _P], _R],
) -> Callable[Concatenate[_Store, _P], _R]:
    """Keep reading the current snapshot, checking quotas and committing together."""
    @wraps(method)
    def locked(self: _Store, /, *args: _P.args, **kwargs: _P.kwargs) -> _R:
        with self._write_lock:
            return method(self, *args, **kwargs)

    return locked


class PersistenceMixin(StoreHost):
    """Mixin providing disk persistence for memory data."""

    _file_revision: FileRevision | None = None

    @staticmethod
    def _default_data() -> dict[str, Any]:
        """Return the default empty data structure."""
        return {**{category: [] for category in CATEGORIES}, "created_at": None, "last_updated": None}

    def _read_data(self) -> tuple[dict, FileRevision]:
        loaded, revision = read_private_json(self.memory_file, strict=True)
        data = self._default_data() | validate_memory_data(loaded)
        if regular_file_revision(self.memory_file) != revision:
            raise RevisionConflict("Memory store replaced during read")
        return data, revision

    @serialized_update
    def _load(self) -> None:
        """Read healthy stores without requiring write access to the directory."""
        revision = regular_file_revision(self.memory_file)
        if revision is not None and revision.size:
            try:
                self.data, self._file_revision = self._read_data()
                return
            except (ValueError, RevisionConflict, FileNotFoundError):
                if not memory_writes_allowed():
                    raise OSError("Could not load memory store") from None
                # The writer may have completed a repair since the first read.

        if not memory_writes_allowed():
            return
        Path(self.memory_file).parent.mkdir(parents=True, exist_ok=True)
        with self._commit_lock:
            self._initialize_or_recover()

    def _initialize_or_recover(self) -> None:
        """Recheck under the commit lock before moving or creating any files."""
        revision = regular_file_revision(self.memory_file)
        if revision is not None and revision.size:
            try:
                self.data, self._file_revision = self._read_data()
                return
            except ValueError:
                if regular_file_revision(self.memory_file) != revision:
                    raise RevisionConflict("Memory store changed before recovery") from None
                self._quarantine_corrupt_file()
                revision = None

        self._file_revision = revision
        initial = self._default_data()
        initial["created_at"] = now_iso()
        if not self._commit_data(initial):
            raise OSError("Could not initialize memory store")

    @serialized_update
    def refresh_if_changed(self) -> None:
        """Refresh under the API's memory lock without serving stale notes on failure."""
        revision = regular_file_revision(self.memory_file)
        if revision == self._file_revision:
            return
        if revision is None:
            self.data = self._default_data()
            self.data["created_at"] = now_iso()
            self._file_revision = None
            return
        try:
            self.data, self._file_revision = self._read_data()
        except ValueError as exc:
            raise OSError("Could not refresh memory store") from exc

    def _quarantine_corrupt_file(self) -> None:
        """Abort initialization if the original cannot be preserved."""
        backup = Path(f"{self.memory_file}.corrupt")
        if os.path.lexists(backup):
            backup = backup.with_name(f"{backup.name}.{uuid4().hex}")
        os.replace(self.memory_file, backup)
        logger.warning("Corrupt memory file preserved before reinitialization")

    def _write_data(self, path: str | Path, data: dict | None = None) -> FileRevision:
        """Write a staged update or export the committed store."""
        payload = self.data if data is None else data
        if Path(path).absolute() == Path(self.memory_file).absolute():
            return write_private_json(path, payload, expected=self._file_revision)
        return write_private_json(path, payload)

    def _commit_data(self, candidate: dict) -> bool:
        """Publish the new in-memory state only after the atomic write succeeded."""
        if not memory_writes_allowed() or not self._save(candidate):
            return False
        self.data = candidate
        return True

    def _save(self, candidate: dict) -> bool:
        """Reject stale updates and leave the last committed revision intact on error."""
        try:
            Path(self.memory_file).parent.mkdir(parents=True, exist_ok=True)
            with self._commit_lock:
                if regular_file_revision(self.memory_file) != self._file_revision:
                    logger.warning("Memory file changed before save, refusing stale update")
                    return False
                candidate["last_updated"] = now_iso()
                self._file_revision = self._write_data(self.memory_file, candidate)
                return True
        except Exception as exc:
            logger.error(f"Memory write failed ({type(exc).__name__})")
            return False
