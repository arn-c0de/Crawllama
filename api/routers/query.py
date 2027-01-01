"""Query endpoints: standard / multi-hop (/query) and adaptive (/query-adaptive)."""
import logging
import time

from fastapi import APIRouter, Depends

from api import runtime
from api.dependencies import QUERY_ACCESS, get_principal_id
from api.errors import http_errors, require_available
from api.models import (
    AdaptiveQueryRequest,
    AdaptiveQueryResponse,
    QueryRequest,
    QueryResponse,
)
from core.agent.answers import checked_multihop_result, conversation_args, record_multihop_answer
from core.agent.constants import DEFAULT_HISTORY_CHARS
from core.agent.intents import session_route
from core.agent.routing import direct_search_result, is_osint_query

logger = logging.getLogger("crawllama")

router = APIRouter()


async def _run_multihop_query(request: QueryRequest, start_time: float, principal_id: str) -> QueryResponse:
    """Run the shared reasoning graph with the caller's memory and hop limit."""
    def query() -> QueryResponse:
        search_agent = runtime.agent
        if search_agent is not None and not getattr(search_agent, "enable_web", True):
            return _standard_answer(request, start_time, use_tools=False)
        agent = require_available(runtime.multihop_agent, "Multi-hop agent not available")
        result = checked_multihop_result(
            agent.query(
                request.query, max_hops=request.max_hops, **conversation_args(search_agent, request.query)
            ),
            allow_empty=True,
        )
        response = QueryResponse(
            answer=result["answer"],
            confidence=result.get("confidence"),
            steps=result.get("steps"),
            search_queries=result.get("search_queries"),
            reasoning_path=result.get("reasoning_path"),
            elapsed_time=time.monotonic() - start_time,
            cached=False,
        )
        if runtime.sessions is not None:
            record_multihop_answer(
                runtime.sessions.get(principal_id), request.query, result,
                getattr(search_agent, "context_limit_small", DEFAULT_HISTORY_CHARS),
            )
        return response

    return await runtime.run_agent_operation(query, principal_id=principal_id)


def _standard_answer(request: QueryRequest, start_time: float, *, use_tools: bool) -> QueryResponse:
    """Resolve the current agent after the caller acquires the session lock."""
    agent = require_available(runtime.agent, "Agent not available")
    answer = agent.query(request.query, use_tools=use_tools and bool(getattr(agent, "enable_web", True)))
    return QueryResponse(
        answer=answer,
        elapsed_time=time.monotonic() - start_time,
        cached=getattr(agent, "last_query_cached", False) is True,
    )


async def _run_standard_query(
    request: QueryRequest, start_time: float, principal_id: str, *, use_tools: bool
) -> QueryResponse:
    return await runtime.run_agent_operation(
        _standard_answer, request, start_time, principal_id=principal_id, use_tools=use_tools
    )


@router.post("/query", response_model=QueryResponse, dependencies=QUERY_ACCESS)
async def query_endpoint(request: QueryRequest, principal_id: str = Depends(get_principal_id)):
    """
    Main query endpoint for processing search queries.

    Args:
        request: Query request with parameters

    Returns:
        Query response with answer and metadata
    """
    start_time = time.monotonic()

    with http_errors("Query processing failed. Please check your input and try again."):
        logger.info("Processing query (multihop=%s)", request.use_multihop)

        route = session_route(request.query)
        if route:
            logger.info("Using SearchAgent for session request (%s)", route)

        tools_enabled = request.use_tools and bool(getattr(runtime.agent, "enable_web", True))
        if request.use_multihop and tools_enabled and route is None:
            return await _run_multihop_query(request, start_time, principal_id)
        return await _run_standard_query(
            request, start_time, principal_id, use_tools=tools_enabled and (route is None or route.use_tools)
        )


def _direct_answer(request: AdaptiveQueryRequest) -> dict | None:
    """Answer requests that depend on the SearchAgent's session or OSINT operators.

    Same rule as the CLI: the multi-hop agent has neither, so these requests
    must not be routed by complexity. None means: use the adaptive system.
    """
    agent = runtime.agent
    if agent is None or not request.use_tools or not getattr(agent, "enable_web", False):
        return None
    route = session_route(request.query)
    if route:
        use_tools, complexity = route.use_tools, "result_reference" if route == "result_reference" else "standard"
        reason = f"Session request ({route}) - bypassed adaptive routing"
    elif is_osint_query(agent, request.query):
        use_tools, complexity, reason = True, "osint", "OSINT query - bypassed adaptive routing"
    else:
        return None
    started = time.monotonic()
    result = direct_search_result(
        agent.query(request.query, use_tools=use_tools), complexity, reason, use_tools=use_tools,
    )
    result["metadata"]["elapsed_time"] = time.monotonic() - started
    return result


@router.post("/query-adaptive", response_model=AdaptiveQueryResponse, dependencies=QUERY_ACCESS)
async def adaptive_query_endpoint(
    request: AdaptiveQueryRequest, principal_id: str = Depends(get_principal_id)
):
    """
    Adaptive query endpoint with intelligent agent selection.

    Uses the Adaptive Hopping System to automatically select the best agent
    (SearchAgent or MultiHopReasoningAgent) based on query complexity.

    Features:
    - Automatic complexity detection (LOW/MID/HIGH)
    - Confidence-based escalation
    - Resource-aware degradation
    - Force complexity override
    - Detailed strategy metadata

    Args:
        request: Adaptive query request with parameters

    Returns:
        Adaptive query response with answer, strategy, and metadata
    """
    with http_errors("Adaptive query processing failed"):
        logger.info(
            "Processing adaptive query (force_complexity=%s, enable_escalation=%s)",
            request.force_complexity,
            request.enable_escalation
        )

        def run() -> dict:
            processor = require_available(
                runtime.adaptive_query_processor,
                "Adaptive Hopping System not available. Please check system configuration.",
            )
            direct = _direct_answer(request)
            if direct is not None:
                return direct
            return processor.process_query(
                query=request.query,
                force_complexity=request.force_complexity,
                enable_escalation=request.enable_escalation,
                use_tools=request.use_tools,
            )

        # Offloaded: blocking sync HTTP + LLM work must not stall the event loop.
        result = await runtime.run_agent_operation(run, principal_id=principal_id)

        logger.info(
            f"Adaptive query completed | "
            f"Complexity: {result['strategy']['complexity']} | "
            f"Agent: {result['strategy']['agent_type']} | "
            f"Attempts: {result['metadata']['attempts']} | "
            f"Time: {result['metadata']['elapsed_time']:.2f}s"
        )

        return AdaptiveQueryResponse(
            answer=result["answer"],
            confidence=result.get("confidence"),
            strategy=result["strategy"],
            metadata=result["metadata"],
            steps=result.get("steps"),
            search_queries=result.get("search_queries"),
            reasoning_path=result.get("reasoning_path")
        )
