"""Resource ownership for search, reasoning and adaptive routing."""
import logging
from typing import Any

from core.robustness import health_checker

logger = logging.getLogger("crawllama")


def close_clients(*clients: Any, keep: tuple = ()) -> None:
    """Release distinct clients and tool registries independently."""
    seen = {id(client) for client in keep}
    for client in clients:
        if client is None or id(client) in seen:
            continue
        seen.add(id(client))
        try:
            close = getattr(client, "close", None)
            if callable(close):
                close()
        except Exception as exc:
            logger.warning("Agent resource cleanup failed (%s)", type(exc).__name__)


def _clients(agent, multihop, processor) -> tuple:
    manager = getattr(processor, "adaptive_manager", None)
    return (
        getattr(agent, "llm", None),
        getattr(multihop, "llm", None),
        getattr(manager, "llm", None),
        getattr(agent, "tool_registry", None),
        getattr(multihop, "tool_registry", None),
    )


def release_agents(agent, multihop=None, processor=None, *, replacement: tuple | None = None) -> None:
    """Release a retired group without affecting resources reused by a successor."""
    if agent is not None and (replacement is None or replacement[0] is not agent):
        health_checker.unregister_check("llm", owner=agent)
    keep = _clients(*replacement) if replacement is not None else ()
    close_clients(*_clients(agent, multihop, processor), keep=keep)
