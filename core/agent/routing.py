"""Query routing shared by the interactive CLI, the web chat and ``/query-adaptive``.

All send a query through :func:`route_query`, so the same input reaches the
same agent and returns the same adaptive-style result in every frontend. Where
the API endpoint deliberately differs, it says so with an argument.
"""
from __future__ import annotations

import logging
import time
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


def direct_route(agent: SearchAgent, query: str, *, measure_elapsed: bool = False) -> dict[str, Any] | None:
    """Answer session requests and OSINT queries on the SearchAgent.

    Both depend on its session or its operators, which the multi-hop agent
    does not have, so they must not be routed by complexity. None means: the
    query belongs to the Adaptive System.

    ``measure_elapsed`` reports the duration in the metadata; without it the
    field stays 0.0.
    """
    route = session_route(query)
    if route:
        use_tools = route.use_tools
        complexity = "result_reference" if route == "result_reference" else "standard"
        reasoning = f"Session request ({route}) - bypassed adaptive routing"
    elif is_osint_query(agent, query):
        logger.info("OSINT query detected - using SearchAgent directly")
        use_tools, complexity, reasoning = True, "osint", "OSINT query - bypassed adaptive routing"
    else:
        return None
    started = time.monotonic()
    result = direct_search_result(agent.query(query, use_tools=use_tools), complexity, reasoning, use_tools=use_tools)
    if measure_elapsed:
        result["metadata"]["elapsed_time"] = time.monotonic() - started
    return result


def route_query(
    agent: SearchAgent | None, adaptive_processor, query: str, *,
    use_web: bool = True, force_complexity: str | None = None,
    enable_escalation: bool | None = None,
    memory_commands: bool = True,
    adaptive_without_web: bool = False,
    measure_elapsed: bool = False,
) -> dict[str, Any]:
    """Run a query through the right pipeline and return an adaptive-style result.

    OSINT queries and result references always use the SearchAgent directly
    (they depend on its session/operators); everything else goes through the
    Adaptive System, or the plain SearchAgent when it is unavailable.

    ``use_web=False`` answers this one query without web search (``--no-web``
    does it for the whole process). ``force_complexity`` picks the adaptive
    level (low, mid, high) instead of the classifier. ``enable_escalation``
    defaults to "only when no level is forced".

    The CLI and the web chat use the defaults. ``/query-adaptive`` differs in
    three points, each an explicit argument:

    - ``memory_commands=False``: ``remember``/``recall``/``forget`` are not run
      here, because the API's memory endpoints check roles that a query
      request does not.
    - ``adaptive_without_web=True``: a query without web search still goes to
      the Adaptive System, which answers it on its lowest level and reports
      that strategy, instead of the plain SearchAgent. The processor is then
      required, and ``agent`` may be None.
    - ``measure_elapsed=True``: direct answers report their duration.
    """
    if enable_escalation is None:
        enable_escalation = force_complexity is None

    if memory_commands:
        # Explicit memory commands run locally, also without web search.
        reply = run_memory_command(query)
        if reply is not None:
            return direct_search_result(reply, "standard", "Memory command", use_tools=False)

    # Multi-hop has its own search registry, independent of SearchAgent.tools.
    if agent is None or not (use_web and getattr(agent, "enable_web", False)):
        if adaptive_without_web:
            # The request's own flag: the processor combines it with its agent's setting.
            return adaptive_processor.process_query(
                query=query, force_complexity=force_complexity, enable_escalation=enable_escalation,
                use_tools=use_web,
            )
        if agent is None:
            raise ValueError("route_query() needs a SearchAgent unless adaptive_without_web is set")
        # The document index is local. ToolsFlow never passes these questions to a web tool.
        local_search = agent.enable_web and session_route(query) is SessionRoute.DOCUMENTS
        return direct_search_result(
            agent.query(query, use_tools=local_search), "standard", "Web search disabled", use_tools=local_search,
        )

    direct = direct_route(agent, query, measure_elapsed=measure_elapsed)
    if direct is not None:
        return direct
    if adaptive_processor is None:
        return direct_search_result(agent.query(query), "standard", "Adaptive System not available")
    return adaptive_processor.process_query(
        query=query, force_complexity=force_complexity, enable_escalation=enable_escalation,
    )
