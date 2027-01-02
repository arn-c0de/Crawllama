"""What the memory mixins expect from the class they are mixed into.

Each mixin uses state and helpers that ``MemoryStore`` or a sibling mixin
provides. ``StoreHost`` names that contract for the type checker; at runtime it
is ``object``, so the mixins keep their bases and ``MemoryStore`` its MRO.
"""
from pathlib import Path
from threading import RLock
from typing import TYPE_CHECKING, Any, Protocol

from filelock import BaseFileLock

from utils.private_files import FileRevision

if TYPE_CHECKING:
    class StoreHost(Protocol):
        """State set by ``MemoryStore.__init__`` and helpers shared between mixins."""

        data: dict[str, Any]
        memory_file: str
        per_user_limit: int
        global_limit: int
        _write_lock: RLock
        _commit_lock: BaseFileLock

        # PersistenceMixin
        @staticmethod
        def _default_data() -> dict[str, Any]: ...
        def _write_data(self, path: str | Path, data: dict | None = None) -> FileRevision: ...
        def _commit_data(self, candidate: dict) -> bool: ...

        # QuotaMixin
        def _enforce_quotas(self, category: str, user_id: str) -> None: ...
        def _validate_import_quotas(self, candidate: dict) -> None: ...

        # SanitizationMixin
        def _sanitize_email_for_logging(self, email: str) -> str: ...
        def _sanitize_phone_for_logging(self, phone: str) -> str: ...
        def _normalize_phone(self, phone: str) -> str: ...

        # OperationsMixin
        def _replace_category(self, category: str, entries: list[dict]) -> bool: ...
else:
    StoreHost = object
