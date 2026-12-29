"""Reversible conversation state for speculative agent turns."""
import logging
from collections.abc import Callable
from copy import deepcopy
from typing import Any

from core.agent.session import SessionManager

logger = logging.getLogger(__name__)


def session_checkpoint(agent: Any) -> Callable[[], None] | None:
    """Capture a turn and return a callback restoring memory and persisted history."""
    session = getattr(agent, "session", None)
    if isinstance(session, SessionManager):
        snapshot = session.snapshot()

        def restore() -> None:
            session.restore(snapshot)

        save = getattr(agent, "save_session", session.save)
    else:
        history = getattr(session, "conversation_history", None)
        if not isinstance(history, list):
            return None
        rows = deepcopy(history)

        def restore() -> None:
            history[:] = deepcopy(rows)

        save = getattr(agent, "save_session", None)

    def rollback() -> None:
        restore()
        if callable(save):
            try:
                if save() is False:
                    logger.warning("Could not persist restored agent session")
            except Exception as exc:
                logger.warning("Could not persist restored agent session (%s)", type(exc).__name__)

    return rollback
