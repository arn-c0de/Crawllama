"""Per-principal conversation sessions for the shared SearchAgent.

The API serves many clients with one SearchAgent. Its conversation state
(history, last search results, loaded pages) lives entirely in
``agent.session``, so each principal gets its own :class:`SessionManager`
that is swapped in for the duration of a request (under
``runtime.agent_lock``). One client can therefore no longer see or continue
another client's results ("show result #1") or conversation.
"""
from __future__ import annotations

import os
import threading
from collections import OrderedDict
from pathlib import Path

from core.agent.session import SessionManager
from utils.secure_hash import hmac_sha256_hex

DEFAULT_SESSIONS_DIR = "data/sessions"


def principal_file_name(principal_id: str) -> str:
    """File name for a principal's data; the id is hashed so it is filesystem-safe.

    Session and memory files of one principal share this name.
    """
    return f"{hmac_sha256_hex(principal_id, length=32)}.json"


class PrincipalSessions:
    """LRU of per-principal sessions, persisted as one file per principal."""

    def __init__(self, base_dir: str | Path = DEFAULT_SESSIONS_DIR, max_sessions: int = 256, max_history: int = 20):
        self.base_dir = Path(base_dir)
        self.max_sessions = max(0, max_sessions)
        self.max_history = max_history
        self._sessions: OrderedDict[str, SessionManager] = OrderedDict()
        self._lock = threading.Lock()

    def session_file(self, principal_id: str) -> Path:
        """File for a principal; the id is hashed so it is filesystem-safe."""
        return self.base_dir / principal_file_name(principal_id)

    def get(self, principal_id: str) -> SessionManager:
        """Get the latest session while the caller holds the principal's file lock."""
        with self._lock:
            session = self._sessions.get(principal_id)
            if session is None:
                self.base_dir.mkdir(parents=True, exist_ok=True)
                try:
                    os.chmod(self.base_dir, 0o700)  # sessions hold queries/results (PII)
                except OSError:
                    pass
                path = self.session_file(principal_id)
                session = SessionManager(session_file=path, max_history=self.max_history, cache_namespace=path.stem)

            # A different API process may have saved or cleared this principal.
            session.refresh_if_changed()
            self._sessions[principal_id] = session
            self._sessions.move_to_end(principal_id)
            # Evicted sessions stay on disk and are reloaded on next use
            while len(self._sessions) > self.max_sessions:
                self._sessions.popitem(last=False)
            return session
