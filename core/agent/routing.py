"""Query routing shared by the interactive CLI and the web chat.

Both send a query through :func:`route_query`, so the same input reaches the
same agent and returns the same adaptive-style result in either frontend.
"""
from __future__ import annotations

import logging
from typing import TYPE_CHECKING, Any

from core.agent.constants import has_osint_operators
from core.agent.intents import SessionRoute, session_route
from core.agent.memory_commands import run_memory_command

if TYPE_CHECKING:
    from core.agent import SearchAgent

logger = logging.getLogger("crawllama")


def is_osint_query(agent: SearchAgent, query: str) -> bool:
    """Check whether the query uses OSINT operators or has OSINT intent."""
    return has_osint_operators(query) or agent.tools_flow.check_company_osint_intent(query)


def direct_search_result(answer: str, complexity: str, reasoning: str, *, use_tools: bool = True) -> dict[str, Any]:
    """Build a result dict for queries that bypassed adaptive routing."""
    return {
        "answer": answer,
        "confidence": 1.0,
        "strategy": {
            "complexity": complexity,
            "agent_type": "SearchAgent",
            "use_multihop": False,
            "use_tools": use_tools,
            "max_hops": 0,
            "reasoning": [reasoning]
        },
        "metadata": {
            "complexity_analysis": {},
            "resource_status": {},
            "attempts": 1,
            "escalation_history": [],
            "elapsed_time": 0.0
        }
    }


def route_query(
    agent: SearchAgent, adaptive_processor, query: str, *,
    use_web: bool = True, force_complexity: str | None = None,
) -> dict[str, Any]:
    """Run a query through the right pipeline and return an adaptive-style result.

    OSINT queries and result references always use the SearchAgent directly
    (they depend on its session/operators); everything else goes through the
    Adaptive System, or the plain SearchAgent when it is unavailable.

    ``use_web=False`` answers this one query without web search (``--no-web``
    does it for the whole process). ``force_complexity`` picks the adaptive
    level (low, mid, high) instead of the classifier and stays on it.
    """
    # Explicit memory commands run locally, also without web search.
    reply = run_memory_command(query)
    if reply is not None:
        return direct_search_result(reply, "standard", "Memory command", use_tools=False)

    # Multi-hop has its own search registry, independent of SearchAgent.tools.
    if not (use_web and agent.enable_web):
        # The document index is local. ToolsFlow never passes these questions to a web tool.
        local_search = agent.enable_web and session_route(query) is SessionRoute.DOCUMENTS
        return direct_search_result(
            agent.query(query, use_tools=local_search), "standard", "Web search disabled", use_tools=local_search,
        )

    route = session_route(query)
    if route:
        return direct_search_result(
            agent.query(query, use_tools=route.use_tools),
            "result_reference" if route == "result_reference" else "standard",
            f"Session request ({route}) - bypassed adaptive routing",
            use_tools=route.use_tools,
        )
    if is_osint_query(agent, query):
        logger.info("OSINT query detected - using SearchAgent directly")
        return direct_search_result(
            agent.query(query, use_tools=True), "osint", "OSINT query - bypassed adaptive routing"
        )
    if adaptive_processor is None:
        return direct_search_result(agent.query(query), "standard", "Adaptive System not available")
    return adaptive_processor.process_query(
        query=query, force_complexity=force_complexity, enable_escalation=force_complexity is None,
    )
