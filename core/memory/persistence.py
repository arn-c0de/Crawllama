"""Atomic persistence and version checks for memory stores."""

import os
from pathlib import Path
from uuid import uuid4

from utils.logger import Logger
from utils.private_files import FileRevision, file_revision, read_private_json, write_private_json

from .constants import CATEGORIES, now_iso
from .validation import validate_memory_data

logger = Logger.get(__name__)


class PersistenceMixin:
    """Mixin providing disk persistence for memory data."""

    _file_revision: FileRevision | None = None

    @staticmethod
    def _default_data():
        """Return the default empty data structure."""
        return {**{category: [] for category in CATEGORIES}, "created_at": None, "last_updated": None}

    def _read_data(self) -> tuple[dict, FileRevision]:
        loaded, revision = read_private_json(self.memory_file)
        return self._default_data() | validate_memory_data(loaded), revision

    def _load(self) -> None:
        """Initialize from disk, preserving malformed JSON before creating a new file."""
        revision = file_revision(self.memory_file)
        if revision is not None and revision.size:
            try:
                self.data, self._file_revision = self._read_data()
                return
            except ValueError:
                self._quarantine_corrupt_file()
                revision = None

        self._file_revision = revision
        self.data["created_at"] = now_iso()
        self._commit_data(self.data.copy())

    def refresh_if_changed(self) -> None:
        """Refresh under the API's memory lock without serving stale notes on failure."""
        revision = file_revision(self.memory_file)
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
        if backup.exists():
            backup = backup.with_name(f"{backup.name}.{uuid4().hex}")
        os.replace(self.memory_file, backup)
        logger.warning("Corrupt memory file preserved before reinitialization")

    def _write_data(self, path, data: dict | None = None) -> FileRevision:
        """Write a staged update or export the committed store."""
        return write_private_json(path, self.data if data is None else data)

    def _commit_data(self, candidate: dict) -> bool:
        """Publish the new in-memory state only after the atomic write succeeded."""
        if not self._save(candidate):
            return False
        self.data = candidate
        return True

    def _save(self, candidate: dict) -> bool:
        """Reject stale updates and leave the last committed revision intact on error."""
        try:
            Path(self.memory_file).parent.mkdir(parents=True, exist_ok=True)
            if file_revision(self.memory_file) != self._file_revision:
                logger.warning("Memory file changed before save, refusing stale update")
                return False
            candidate["last_updated"] = now_iso()
            self._file_revision = self._write_data(self.memory_file, candidate)
            return True
        except Exception as exc:
            logger.error(f"Memory write failed ({type(exc).__name__})")
            return False
