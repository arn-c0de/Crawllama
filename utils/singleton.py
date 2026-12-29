"""Lazy, thread-safe module singletons.

Replaces the hand-written ``global _x; if _x is None: _x = X()`` accessor that
was copied into many modules. Unlike that pattern (and ``functools.cache``),
concurrent first calls cannot create two instances, which matters for
managers holding security state (API keys, roles, CSRF tokens, audit log).
"""
import functools
import threading
from collections.abc import Callable
from typing import Generic, TypeVar

T = TypeVar("T")


class _LazySingleton(Generic[T]):
    def __init__(self, factory: Callable[[], T]):
        self._factory = factory
        self._instance: T | None = None
        self._created = False
        self._lock = threading.Lock()
        functools.update_wrapper(self, factory)

    def __call__(self) -> T:
        with self._lock:
            if not self._created:
                self._instance = self._factory()
                self._created = True
            return self._instance  # type: ignore[return-value]

    def peek(self) -> T | None:
        """The instance if one was created, without creating it."""
        with self._lock:
            return self._instance if self._created else None

    def cache_clear(self) -> None:
        """Drop the instance; the next call creates a new one (tests)."""
        self.take()

    def take(self) -> T | None:
        """Detach the current instance atomically for cleanup outside the lock."""
        with self._lock:
            instance = self._instance
            self._instance = None
            self._created = False
            return instance


def lazy_singleton(factory: Callable[[], T]) -> _LazySingleton[T]:
    """Decorate a no-argument factory: the first call creates, later calls reuse.

    Example::

        @lazy_singleton
        def get_rbac_manager() -> RBACManager:
            return RBACManager()
    """
    return _LazySingleton(factory)
