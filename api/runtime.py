"""Mutable runtime singletons shared between app startup and the routers.

These are populated by ``api.startup.startup`` and read by endpoints. Keeping
them on a dedicated module (rather than as ``app`` globals) lets the extracted
routers reach the same live objects without importing the app module. Tests
set the relevant attributes directly, e.g. ``runtime.agent = mock_agent``.
"""
from __future__ import annotations

import threading
from contextlib import contextmanager
from pathlib import Path
from typing import TYPE_CHECKING, Any

from filelock import FileLock

from api.security_config import API_KEY, hash_api_key_for_logging
from core.memory.store import MemoryStore, use_memory_store
from core.osint.compliance import use_osint_principal
from utils.secure_hash import hmac_sha256_hex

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

# Per-principal sessions (set at startup; None -> the agent's own session)
sessions: Any | None = None


@contextmanager
def principal_memory(principal_id: str):
    """Bind memory and OSINT usage throughout an authenticated operation."""
    with use_osint_principal(principal_id), _principal_memory_store(principal_id):
        yield


@contextmanager
def _principal_memory_store(principal_id: str):
    if principal_id in {"dev", hash_api_key_for_logging(API_KEY)}:
        with legacy_memory_lock:
            store = memory_store
            if store is None:
                yield
            else:
                with use_memory_store(lambda: store):
                    yield
        return

    directory = (sessions.base_dir if sessions else Path("data/sessions")) / "memory"
    directory.mkdir(mode=0o700, parents=True, exist_ok=True)
    path = directory / f"{hmac_sha256_hex(principal_id, length=32)}.json"
    with FileLock(f"{path}.lock"), use_memory_store(lambda: MemoryStore(memory_file=str(path))):
        yield


def run_with_agent_lock(func, *args, principal_id: str | None = None, **kwargs):
    """Call ``func`` under :data:`agent_lock` with the principal's session active.

    Use via ``asyncio.to_thread`` so the event loop is never blocked.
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
        default_session = agent.session
        agent.session = sessions.get(principal_id)
        try:
            return func(*args, **kwargs)
        finally:
            agent.session = default_session
