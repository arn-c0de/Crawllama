"""Component construction shared by the CLI (``main.py``) and the API (``api.startup``).

These builders raise on failure; each caller decides how to report it
(rich console output in the CLI, logging in the API) and whether to degrade.
"""
from __future__ import annotations

from typing import Any

from core.agent_runtime import close_clients


def build_adaptive_system(
    config: dict,
    agent: Any,
    multihop_agent: Any,
    system_monitor: Any = None,
    performance_tracker: Any = None,
) -> tuple[Any, Any]:
    """Build the Adaptive Hopping System; return ``(manager, processor)``.

    The complexity-detection LLM is provider-aware, so cloud configs get
    working adaptive features too.
    """
    from core.adaptive_integration import initialize_adaptive_system
    from core.cloud_llm_client import create_llm_client_from_config

    # Classification precedes the search and can share its client and limits.
    llm = getattr(agent, "llm", None) if getattr(agent, "config", None) is config else None
    owns_client = llm is None
    if owns_client:
        llm = create_llm_client_from_config(config.get("llm", {}))
    try:
        return initialize_adaptive_system(
            llm=llm,
            agent=agent,
            multihop_agent=multihop_agent,
            system_monitor=system_monitor,
            performance_tracker=performance_tracker,
        )
    except BaseException:
        if owns_client:
            close_clients(llm)
        raise


def get_health_monitoring() -> tuple[Any, Any]:
    """Return ``(system_monitor, performance_tracker)``; raises if unavailable."""
    from core.health import get_performance_tracker, get_system_monitor

    return get_system_monitor(), get_performance_tracker()
