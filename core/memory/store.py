"""
MemoryStore class composed from all mixins, plus the singleton accessor.
"""

from collections.abc import Callable, Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from functools import cache
from threading import Lock

from filelock import FileLock

from utils.private_files import path_lock

from .breach import BreachIntelMixin
from .constants import DEFAULT_GLOBAL_LIMIT, DEFAULT_PER_USER_LIMIT
from .export import ExportImportMixin
from .operations import OperationsMixin
from .persistence import PersistenceMixin
from .quotas import QuotaMixin
from .sanitization import SanitizationMixin

DEFAULT_MEMORY_FILE = "data/memory.json"


class MemoryStore(
    PersistenceMixin,
    QuotaMixin,
    SanitizationMixin,
    OperationsMixin,
    BreachIntelMixin,
    ExportImportMixin,
):
    """
    Persistent storage for OSINT intelligence data.
    Stores emails, phones, IPs, usernames, and custom notes.

    Security Features:
    - Per-user quotas to prevent memory exhaustion DoS
    - Global limits as fallback protection
    - User ID tracking for audit and accountability
    """

    def __init__(
        self,
        memory_file: str = DEFAULT_MEMORY_FILE,
        per_user_limit: int = DEFAULT_PER_USER_LIMIT,
        global_limit: int = DEFAULT_GLOBAL_LIMIT,
    ):
        """
        Initialize memory store.

        Args:
            memory_file: Path to persistent memory JSON file
            per_user_limit: Maximum entries per user per category (default: 100)
            global_limit: Maximum total entries per category (default: 1000)
        """
        self.memory_file = memory_file
        self._write_lock = path_lock(memory_file)
        # API operations may already hold <path>.lock for the entire request.
        # This separate reentrant lock also covers CLI and standalone writers.
        self._commit_lock = FileLock(f"{memory_file}.commit.lock", timeout=5)
        self.per_user_limit = per_user_limit
        self.global_limit = global_limit
        self.data = self._default_data()
        self._load()


# Global instance
_memory_store = None
_singleton_lock = Lock()
_scoped_store: ContextVar[Callable[[], MemoryStore] | None] = ContextVar("memory_store", default=None)


@contextmanager
def use_memory_store(factory: Callable[[], MemoryStore]) -> Iterator[None]:
    """Resolve the request's store lazily and reuse it for the whole operation."""
    token = _scoped_store.set(cache(factory))
    try:
        yield
    finally:
        _scoped_store.reset(token)


def get_memory_store() -> MemoryStore:
    """Return the request's store or the local singleton."""
    global _memory_store
    factory = _scoped_store.get()
    if factory is not None:
        return factory()
    with _singleton_lock:
        if _memory_store is None:
            _memory_store = MemoryStore()
        return _memory_store
