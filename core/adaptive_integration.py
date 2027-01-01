"""
Integration module for Adaptive Hops functionality in CrawlLama API.

This module provides integration functions to add adaptive agent selection
to the existing CrawlLama API endpoints.

Author: CrawlLama Team
Version: 1.0.0
"""

import logging
import time
from typing import Any

from core import telemetry
from core.adaptive_hops import AdaptiveConfig, AdaptiveHopManager, ComplexityLevel
from core.agent.answers import (
    checked_multihop_result,
    conversation_args,
    is_usable_answer,
    multihop_failure,
    record_multihop_answer,
)
from core.agent.confidence import estimate_confidence
from core.agent.constants import DEFAULT_HISTORY_CHARS, LLM_FAILURE_ANSWER
from core.agent.followups import has_reference
from core.agent.injection_guard import is_prompt_injection_attempt
from core.agent.intents import session_route
from core.agent.privacy_guard import is_private_person_lookup
from core.agent.session import SessionManager
from core.agent.session_checkpoint import session_checkpoint
from core.robustness import MAX_QUERY_LENGTH, normalize_query_text

logger = logging.getLogger(__name__)


class AdaptiveQueryProcessor:
    """
    Processes queries using adaptive agent selection.

    This class integrates the AdaptiveHopManager with the existing
    SearchAgent and MultiHopReasoningAgent to provide intelligent
    agent selection.
    """

    def __init__(
        self,
        agent,  # SearchAgent
        multihop_agent,  # MultiHopReasoningAgent
        adaptive_manager: AdaptiveHopManager,
        max_escalation_attempts: int = 2
    ):
        """
        Initialize the adaptive query processor.

        Args:
            agent: SearchAgent instance
            multihop_agent: MultiHopReasoningAgent instance
            adaptive_manager: AdaptiveHopManager instance
            max_escalation_attempts: Maximum escalation attempts
        """
        self.agent = agent
        self.multihop_agent = multihop_agent
        self.adaptive_manager = adaptive_manager
        # Clamp to at least one attempt; zero/negative would otherwise crash
        # the escalation loop before producing any result.
        self.max_escalation_attempts = max(1, max_escalation_attempts)

        logger.info("AdaptiveQueryProcessor initialized")

    def process_query(
        self,
        query: str,
        force_complexity: str | None = None,
        enable_escalation: bool = True,
        *,
        use_tools: bool = True,
    ) -> dict[str, Any]:
        """
        Process a query using adaptive agent selection.

        Args:
            query: User query string
            force_complexity: Force specific complexity ("low", "mid", "high")
            enable_escalation: Enable confidence-based escalation
            use_tools: Allow tools and multi-hop routing for this request

        Returns:
            Response dictionary with answer and metadata
        """
        start_time = time.monotonic()

        strategy, enable_escalation = self._initial_strategy(
            query, force_complexity, enable_escalation, use_tools
        )
        result, strategy, attempt, escalation_history = self._run_with_escalation(
            query, strategy, enable_escalation
        )

        if strategy["use_multihop"]:
            session = getattr(self.agent, "session", None)
            if isinstance(session, SessionManager):
                record_multihop_answer(
                    session, query, result, getattr(self.agent, "context_limit_small", DEFAULT_HISTORY_CHARS)
                )

        response = self._build_response(result, strategy, attempt, escalation_history, start_time)

        logger.info(
            f"Query processing completed | "
            f"Complexity: {strategy['complexity']} | "
            f"Agent: {strategy['agent_type']} | "
            f"Attempts: {attempt} | "
            f"Time: {response['metadata']['elapsed_time']:.2f}s"
        )

        return response

    def _initial_strategy(
        self, query: str, force_complexity: str | None, enable_escalation: bool, use_tools: bool
    ) -> tuple[dict[str, Any], bool]:
        """Apply guards and session constraints before invoking the classifier."""
        normalized = normalize_query_text(query) if isinstance(query, str) and len(query) <= MAX_QUERY_LENGTH else ""
        tools_enabled = use_tools and getattr(self.agent, "enable_web", True)
        if (not normalized or not tools_enabled or is_private_person_lookup(normalized)
                or is_prompt_injection_attempt(normalized)):
            force_complexity = "low"
            enable_escalation = False
        elif route := session_route(normalized):
            # Keep session commands and local documents on the single-pass agent.
            force_complexity = "mid" if route.use_tools else "low"
            enable_escalation = False
        forced_complexity = self._parse_forced_complexity(force_complexity)
        strategy = self.adaptive_manager.decide_agent_strategy(
            query,
            force_complexity=forced_complexity
        )

        if (
            forced_complexity is None and strategy["complexity"] == ComplexityLevel.LOW.value
            and has_reference(normalized) and conversation_args(self.agent, normalized)
        ):
            # The classifier sees no conversation: "Wie alt ist er?" looks trivial,
            # but the age was never mentioned. The agent still decides on a tool.
            strategy = self.adaptive_manager.decide_agent_strategy(query, force_complexity=ComplexityLevel.MID)
            strategy["reasoning"].append("Refers to the conversation: tools allowed")

        if not tools_enabled:
            strategy["reasoning"].append("Tools disabled, escalation skipped")
        elif strategy["use_multihop"] and self.multihop_agent is None:
            strategy = self.adaptive_manager.search_fallback_strategy(strategy)
            enable_escalation = False

        return strategy, enable_escalation

    @staticmethod
    def _parse_forced_complexity(force_complexity: str | None) -> ComplexityLevel | None:
        """Convert a force_complexity string to a ComplexityLevel, if valid."""
        if not force_complexity:
            return None

        try:
            return ComplexityLevel(force_complexity.lower())
        except ValueError:
            logger.warning("Invalid complexity level: %s", force_complexity)  # lgtm[py/log-injection] - parameterized logging; false positive
            return None

    def _next_strategy(
        self, strategy: dict[str, Any], confidence: float | None, attempt: int
    ) -> dict[str, Any] | None:
        """Report an escalation only if the selected agent is available."""
        escalate, candidate = self.adaptive_manager.should_escalate(
            strategy, confidence=confidence, attempt_count=attempt,
        )
        if not escalate or (candidate and candidate["use_multihop"] and self.multihop_agent is None):
            candidate = None
        telemetry.emit(
            "adaptive.decision", from_complexity=strategy["complexity"],
            confidence=confidence, escalate=candidate is not None, attempt=attempt,
        )
        if candidate is not None:
            telemetry.emit(
                "adaptive.escalated",
                **{"from": strategy["complexity"], "to": candidate["complexity"], "attempt": attempt},
            )
        return candidate

    def _run_with_escalation(
        self,
        query: str,
        strategy: dict[str, Any],
        enable_escalation: bool
    ) -> tuple[dict[str, Any], dict[str, Any], int, list[dict[str, Any]]]:
        """Execute the query, escalating to a stronger agent on low confidence.

        Returns:
            Tuple of (result, final strategy, attempt count, escalation history)
        """
        attempt = 1
        escalation_history: list[dict[str, Any]] = []

        if strategy["use_multihop"]:
            # A query routed directly to MultiHop has no earlier answer to restore.
            result = self._execute_strategy(query, strategy)
            if result.get("fallback") == "multihop_empty":
                strategy = self.adaptive_manager.search_fallback_strategy(strategy)
                attempt += 1
            return result, strategy, attempt, escalation_history

        # Each retry starts from the same state. Keep the checkpoint through
        # the final attempt so a failed retry cannot persist a partial turn.
        can_escalate = enable_escalation and self.max_escalation_attempts > 1
        rollback = session_checkpoint(self.agent) if can_escalate else None
        while True:
            can_retry = can_escalate and attempt < self.max_escalation_attempts
            result = self._execute_strategy(query, strategy)
            if result.get("error") and rollback:
                rollback()
            if not can_retry or result.get("error") or result.get("refused"):
                return result, strategy, attempt, escalation_history

            confidence = result.get("confidence")
            next_strategy = self._next_strategy(strategy, confidence, attempt)
            if next_strategy is None:
                return result, strategy, attempt, escalation_history

            escalation_history.append({
                "attempt": attempt,
                "from_agent": strategy["agent_type"],
                "to_agent": next_strategy["agent_type"],
                "reason": next_strategy.get("escalation_reason"),
                "confidence": confidence,
            })
            attempt += 1

            # The graph must see the pre-query session. Keep the just-completed
            # turn separately so a graph failure never repeats a tool search.
            if next_strategy["use_multihop"]:
                restore_answer = session_checkpoint(self.agent)
                if rollback:
                    rollback()
                graph_result = self._try_multihop(query, next_strategy)
                if graph_result.get("error"):
                    if restore_answer:
                        restore_answer()
                    result = {**result, "fallback": "multihop_reused"}
                    return result, strategy, attempt, escalation_history
                return graph_result, next_strategy, attempt, escalation_history

            if rollback:
                rollback()
            strategy = next_strategy

    @staticmethod
    def _build_response(
        result: dict[str, Any],
        strategy: dict[str, Any],
        attempt: int,
        escalation_history: list[dict[str, Any]],
        start_time: float
    ) -> dict[str, Any]:
        """Assemble the final response dictionary from result and strategy."""
        response = {
            "answer": result.get("answer", ""),
            "confidence": result.get("confidence"),
            "strategy": {
                "complexity": strategy["complexity"],
                "agent_type": strategy["agent_type"],
                "use_multihop": strategy["use_multihop"],
                "use_tools": strategy["use_tools"],
                "max_hops": strategy["max_hops"],
                "reasoning": strategy["reasoning"]
            },
            "metadata": {
                "complexity_analysis": strategy.get("complexity_metadata", {}),
                "resource_status": strategy.get("resource_status", {}),
                "attempts": attempt,
                "escalation_history": escalation_history,
                "elapsed_time": time.monotonic() - start_time
            }
        }

        if result.get("fallback") in ("multihop_empty", "multihop_reused"):
            response["metadata"]["fallback"] = result["fallback"]

        if strategy.get("degraded"):
            response["metadata"]["degraded"] = True

        # Pass through optional fields from the agent result
        for key in ("steps", "search_queries", "reasoning_path"):
            if key in result:
                response[key] = result[key]

        return response

    def _execute_strategy(self, query: str, strategy: dict[str, Any]) -> dict[str, Any]:
        """
        Execute query based on selected strategy.

        Args:
            query: User query
            strategy: Strategy dictionary from AdaptiveHopManager

        Returns:
            Result dictionary
        """
        try:
            if strategy["use_multihop"]:
                return self._run_multihop(query, strategy)
            return self._run_search_agent(query, strategy["use_tools"])

        except Exception as e:
            logger.error("Strategy execution failed (%s)", type(e).__name__)
            # Never put raw exception text into the answer: it is returned to
            # API clients (HTTP 200) and can expose internals.
            return {
                "answer": "Error processing query. Please try again later.",
                "confidence": 0.0,
                "error": str(e)
            }

    def _try_multihop(self, query: str, strategy: dict[str, Any]) -> dict[str, Any]:
        """Normalize graph exceptions and incomplete results before choosing a fallback."""
        try:
            reply = self.multihop_agent.query(
                query, max_hops=strategy.get("max_hops"), **conversation_args(self.agent, query)
            )
        except Exception as exc:
            logger.warning("MultiHop failed (%s)", type(exc).__name__)
            return multihop_failure(type(exc).__name__)
        return checked_multihop_result(reply)

    def _run_multihop(self, query: str, strategy: dict[str, Any]) -> dict[str, Any]:
        """Run the MultiHopReasoningAgent (SearchAgent fallback on an empty answer)."""
        if not self.multihop_agent:
            raise RuntimeError("MultiHopReasoningAgent not available")

        result = self._try_multihop(query, strategy)
        if result.get("error") and self.agent:
            logger.warning("MultiHop returned no answer - falling back to SearchAgent")
            return {**self._run_search_agent(query, use_tools=True), "fallback": "multihop_empty"}
        return result

    def _run_search_agent(self, query: str, use_tools: bool) -> dict[str, Any]:
        """Run the SearchAgent; its confidence is estimated from the answer."""
        if not self.agent:
            raise RuntimeError("SearchAgent not available")

        answer = self.agent.query(query, use_tools=use_tools)
        if not is_usable_answer(answer) or answer.startswith("Invalid input:"):
            notice = answer if isinstance(answer, str) and answer.strip() else LLM_FAILURE_ANSWER
            return {"answer": notice, "confidence": 0.0, "error": "InvalidSearchAnswer"}
        return {"answer": answer, "confidence": self._estimate_confidence(answer)}

    _estimate_confidence = staticmethod(estimate_confidence)

    def get_stats(self) -> dict[str, Any]:
        """
        Get statistics about adaptive processing.

        Returns:
            Statistics dictionary
        """
        return {
            "adaptive_manager": self.adaptive_manager.get_stats(),
            "agents": {
                "search_agent": "available" if self.agent else "unavailable",
                "multihop_agent": "available" if self.multihop_agent else "unavailable"
            }
        }


def initialize_adaptive_system(
    llm,
    agent,
    multihop_agent,
    system_monitor=None,
    performance_tracker=None
) -> tuple:
    """
    Initialize the adaptive hopping system.

    Args:
        llm: Language model instance
        agent: SearchAgent instance
        multihop_agent: MultiHopReasoningAgent instance
        system_monitor: Optional system monitor
        performance_tracker: Optional performance tracker

    Returns:
        Tuple of (adaptive_manager, query_processor)
    """
    # Create adaptive configuration
    config = AdaptiveConfig(enable_resource_monitoring=system_monitor is not None)

    # Initialize adaptive manager
    adaptive_manager = AdaptiveHopManager(
        llm=llm,
        config=config,
        system_monitor=system_monitor,
        performance_tracker=performance_tracker
    )

    # Initialize query processor
    query_processor = AdaptiveQueryProcessor(
        agent=agent,
        multihop_agent=multihop_agent,
        adaptive_manager=adaptive_manager,
        max_escalation_attempts=2
    )

    logger.info("Adaptive system initialized successfully")
    return adaptive_manager, query_processor
