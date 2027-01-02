"""Mutable runtime singletons shared between app startup and the routers.

These are populated by ``api.startup.startup`` and read by endpoints. Keeping
them on a dedicated module (rather than as ``app`` globals) lets the extracted
routers reach the same live objects without importing the app module. Tests
set the relevant attributes directly, e.g. ``runtime.agent = mock_agent``.
"""
from __future__ import annotations

import threading
from collections.abc import Hashable, Iterator
from contextlib import AbstractContextManager, contextmanager, nullcontext
from pathlib import Path
from typing import TYPE_CHECKING, Any

from filelock import FileLock

from api.security_config import API_KEY, derive_key_identity
from api.sessions import DEFAULT_SESSIONS_DIR, PrincipalSessions, principal_file_name
from api.worker_queue import run_serialized_many
from core.memory.store import MemoryStore, use_memory_store
from core.osint.compliance import use_osint_principal

if TYPE_CHECKING:
    from core.agent import SearchAgent
    from core.langgraph_agent import MultiHopReasoningAgent
    from utils.redis_rate_limiter import RedisRateLimiter

# Search / reasoning agents
agent: SearchAgent | None = None
multihop_agent: MultiHopReasoningAgent | None = None

# Persistence / intel memory
memory_store: MemoryStore | None = None

# Health monitoring
system_monitor: Any | None = None
performance_tracker: Any | None = None

# Redis-based rate limiter
redis_rate_limiter: RedisRateLimiter | None = None

# Adaptive hopping system
adaptive_manager: Any | None = None
adaptive_query_processor: Any | None = None

# The SearchAgent's conversation state is not thread-safe. API requests run
# in worker threads, so calls into the agent are serialized with this lock,
# and each principal's own session is swapped in for the call (see
# api.sessions) so clients never share history or search results.
agent_lock = threading.Lock()
legacy_memory_lock = threading.Lock()
_agent_diagnostics = object()
_MAX_PRINCIPAL_OPERATIONS = 12
_MAX_DIAGNOSTIC_OPERATIONS = 4

# Per-principal sessions (set at startup; None -> the agent's own session)
sessions: Any | None = None


def _uses_legacy_memory(principal_id: str) -> bool:
    return principal_id in {"dev", derive_key_identity(API_KEY)}


def _memory_key(principal_id: str) -> tuple[str, str | None]:
    return ("memory", None if _uses_legacy_memory(principal_id) else principal_id)


async def run_memory_operation(func, *args, principal_id: str, **kwargs):
    """Run a memory-scoped operation without touching the shared SearchAgent."""
    def operation():
        with principal_memory(principal_id):
            return func(*args, **kwargs)

    return await run_serialized_many({_memory_key(principal_id): _MAX_PRINCIPAL_OPERATIONS}, operation)


async def run_agent_operation(func, *args, principal_id: str | None = None, **kwargs):
    """Schedule a synchronous operation on the shared, session-bound agent."""
    limits: dict[Hashable, int | None] = {}
    if principal_id is not None:
        limits[_memory_key(principal_id)] = _MAX_PRINCIPAL_OPERATIONS
    limits[agent_lock] = None
    return await run_serialized_many(
        limits, run_with_agent_lock, func, *args, principal_id=principal_id, **kwargs,
    )


async def run_agent_diagnostic(func, *args):
    """Keep stats polling from occupying the agent's whole queue."""
    return await run_serialized_many(
        {_agent_diagnostics: _MAX_DIAGNOSTIC_OPERATIONS, agent_lock: None},
        run_with_agent_lock, func, *args,
    )


@contextmanager
def principal_memory(principal_id: str):
    """Bind memory and OSINT usage throughout an authenticated operation."""
    with use_osint_principal(principal_id), _principal_memory_store(principal_id):
        yield


@contextmanager
def _principal_memory_store(principal_id: str):
    if _uses_legacy_memory(principal_id):
        # The bootstrap and development identities share a store. Serialize
        # their session read/modify/write cycles across API processes too.
        file_lock: AbstractContextManager[object] = nullcontext()
        if isinstance(sessions, PrincipalSessions):
            sessions.base_dir.mkdir(mode=0o700, parents=True, exist_ok=True)
            file_lock = FileLock(sessions.base_dir / "legacy.lock")
        with legacy_memory_lock, file_lock:
            store = memory_store
            if store is None:
                yield
            else:
                def current_store():
                    # Another worker may have changed the file before this
                    # request acquired the lock. Refresh only on actual use.
                    if isinstance(store, MemoryStore):
                        store.refresh_if_changed()
                    return store

                with use_memory_store(current_store):
                    yield
        return

    directory = (sessions.base_dir if sessions else Path(DEFAULT_SESSIONS_DIR)) / "memory"
    directory.mkdir(mode=0o700, parents=True, exist_ok=True)
    path = directory / principal_file_name(principal_id)
    with FileLock(f"{path}.lock"), use_memory_store(lambda: MemoryStore(memory_file=str(path))):
        yield


@contextmanager
def agent_session(target: Any, session: Any) -> Iterator[None]:
    """Make ``session`` the agent's active one, restoring the previous on exit.

    The agent is shared, so callers hold :data:`agent_lock` for the whole block.
    """
    default_session = target.session
    target.session = session
    try:
        yield
    finally:
        target.session = default_session


def run_with_agent_lock(func, *args, principal_id: str | None = None, **kwargs):
    """Call ``func`` under :data:`agent_lock` with the principal's session active.

    Async handlers use ``run_agent_operation`` to queue before entering a thread.
    """
    if principal_id is None:
        with agent_lock:
            return func(*args, **kwargs)
    # Lock order: the principal's memory lock first, then agent_lock. A
    # multi-hop query holds the memory lock for its whole run; waiting for it
    # while holding agent_lock stalled every other principal's queries.
    with principal_memory(principal_id), agent_lock:
        if sessions is None or agent is None:
            return func(*args, **kwargs)
        with agent_session(agent, sessions.get(principal_id)):
            return func(*args, **kwargs)
