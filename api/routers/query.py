"""Query endpoints: standard / multi-hop (/query) and adaptive (/query-adaptive)."""
import asyncio
import logging
import time

from fastapi import APIRouter, Depends

from api import runtime
from api.dependencies import check_rate_limit, get_principal_id
from api.errors import http_errors, require_available
from api.models import (
    AdaptiveQueryRequest,
    AdaptiveQueryResponse,
    QueryRequest,
    QueryResponse,
)
from core.agent.constants import QUICK_RESULT_REFERENCE_PATTERN

logger = logging.getLogger("crawllama")

router = APIRouter()


async def _run_multihop_query(request: QueryRequest, start_time: float, principal_id: str) -> QueryResponse:
    """Run the shared reasoning graph with the caller's memory and hop limit."""
    agent = require_available(runtime.multihop_agent, "Multi-hop agent not available")

    def query():
        with runtime.principal_memory(principal_id):
            return agent.query(request.query, max_hops=request.max_hops)

    result = await asyncio.to_thread(query)

    return QueryResponse(
        answer=result["answer"],
        confidence=result.get("confidence"),
        steps=result.get("steps"),
        search_queries=result.get("search_queries"),
        reasoning_path=result.get("reasoning_path"),
        elapsed_time=time.time() - start_time,
        cached=False
    )


async def _run_standard_query(request: QueryRequest, start_time: float, principal_id: str) -> QueryResponse:
    """Answer a query with the standard search agent."""
    agent = require_available(runtime.agent, "Agent not available")

    answer = await asyncio.to_thread(
        runtime.run_with_agent_lock, agent.query, request.query,
        use_tools=request.use_tools, principal_id=principal_id,
    )

    return QueryResponse(
        answer=answer,
        elapsed_time=time.time() - start_time,
        cached=False
    )


@router.post("/query", response_model=QueryResponse, dependencies=[Depends(check_rate_limit)])
async def query_endpoint(request: QueryRequest, principal_id: str = Depends(get_principal_id)):
    """
    Main query endpoint for processing search queries.

    Args:
        request: Query request with parameters

    Returns:
        Query response with answer and metadata
    """
    start_time = time.time()

    with http_errors("Query processing failed. Please check your input and try again."):
        logger.info("Processing query (multihop=%s)", request.use_multihop)

        # BUGFIX: Check if query is a result reference or uses < prefix
        # These should ALWAYS use SearchAgent, never MultiHopReasoningAgent
        query_lower = request.query.lower().strip()
        is_context_mode = request.query.strip().startswith('<')
        is_result_ref = bool(QUICK_RESULT_REFERENCE_PATTERN.search(query_lower))

        # Force SearchAgent for result references and context-only mode
        use_multihop = request.use_multihop and not is_context_mode and not is_result_ref

        if is_context_mode or is_result_ref:
            logger.info(f"Forcing SearchAgent (context_mode={is_context_mode}, result_ref={is_result_ref})")

        if use_multihop:
            return await _run_multihop_query(request, start_time, principal_id)
        return await _run_standard_query(request, start_time, principal_id)


@router.post("/query-adaptive", response_model=AdaptiveQueryResponse, dependencies=[Depends(check_rate_limit)])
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

        processor = require_available(
            runtime.adaptive_query_processor,
            "Adaptive Hopping System not available. Please check system configuration.",
        )

        # Process query with adaptive system (offloaded; it performs blocking
        # sync HTTP + LLM work that must not stall the event loop).
        result = await asyncio.to_thread(
            runtime.run_with_agent_lock,
            processor.process_query,
            query=request.query,
            force_complexity=request.force_complexity,
            enable_escalation=request.enable_escalation,
            principal_id=principal_id,
        )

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
