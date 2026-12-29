"""
Adaptive Agent Hopping System for CrawlLama

This module provides intelligent agent selection based on query complexity,
system resources, and performance metrics. It automatically routes queries
to the most appropriate agent (SearchAgent or MultiHopReasoningAgent) with
optimal configuration.

Author: CrawlLama Team
Version: 1.0.0
"""

import logging
import re
from dataclasses import dataclass
from enum import Enum
from typing import Any

from core.agent.constants import mentions_local_documents
from utils.patterns import contains_any_word as _contains_any_word

logger = logging.getLogger(__name__)

# Values of a strategy's "agent_type"
SEARCH_AGENT = "SearchAgent"
MULTIHOP_AGENT = "MultiHopReasoningAgent"

# Query length (characters) below which a query counts as simple / medium
_SHORT_QUERY_CHARS = 50
_LONG_QUERY_CHARS = 150
# should_escalate() refuses once this many attempts were made
_MAX_ESCALATION_ATTEMPTS = 2


class ComplexityLevel(Enum):
    """Query complexity levels for agent selection."""
    LOW = "low"      # Simple, factual queries - use SearchAgent without tools
    MID = "mid"      # Medium queries requiring web search - use SearchAgent with tools
    HIGH = "high"    # Complex, multi-step queries - use MultiHopReasoningAgent


@dataclass
class AdaptiveConfig:
    """Configuration for adaptive agent hopping."""
    # Complexity thresholds
    enable_resource_monitoring: bool = True
    enable_confidence_escalation: bool = True

    # Resource thresholds (%)
    cpu_threshold_high: float = 80.0
    memory_threshold_high: float = 85.0

    # Confidence thresholds
    confidence_low: float = 0.5
    confidence_medium: float = 0.7
    confidence_high: float = 0.85

    # Max hops configuration per complexity
    max_hops_low: int = 0
    max_hops_mid: int = 1
    max_hops_high: int = 5

    # Fallback behavior
    fallback_on_resource_constraint: bool = True
    degraded_mode_max_hops: int = 2


# Words hinting at a multi-part question
MULTI_PART_INDICATORS = ["and", "also", "additionally", "compare", "versus", "vs"]
# Temporal/sequential indicators
TEMPORAL_INDICATORS = ["after", "before", "then", "first", "next", "finally", "steps"]
# Explicit lookup intent (EN + DE): web, current information, sources, Wikipedia,
# local documents. Any of these floors LOW to MID so the tools stay on.
SEARCH_INTENT_INDICATORS = [
    "search", "google", "look up", "lookup", "find", "web", "internet", "online",
    "latest", "current", "news", "today", "source", "sources", "wikipedia", "wiki",
    "documents", "my files",
    "suche", "suchen", "finde", "finden", "recherche", "recherchier", "im netz", "durchsuche",
    "aktuell", "aktuelle", "aktuellen", "neueste", "neuesten", "heute", "derzeit", "nachrichten",
    "quelle", "quellen", "nachschlagen", "schlag", "dokumente", "dokumenten",
]

COMPLEXITY_PROMPT_TEMPLATE = """Analyze this query and classify its complexity:

Query: "{query}"

Classification criteria:
- LOW: Simple factual question, single-step answer (e.g., "What is the capital of France?")
- MID: Requires web search or specific information (e.g., "Latest news about AI")
- HIGH: Multi-step reasoning, comparisons, or complex analysis (e.g., "Compare the economic impact of X and Y, then analyze trends")

Respond ONLY with: LOW, MID, or HIGH"""


def _length_bucket(query_length: int) -> str:
    """Query length heuristic: simple / medium / complex."""
    if query_length < _SHORT_QUERY_CHARS:
        return "simple"
    if query_length < _LONG_QUERY_CHARS:
        return "medium"
    return "complex"


def _heuristic_complexity(query_length: int, has_multi_parts: bool, has_temporal: bool) -> ComplexityLevel:
    """Fallback classification when the LLM is unavailable."""
    if has_temporal or has_multi_parts or query_length > _LONG_QUERY_CHARS:
        return ComplexityLevel.HIGH
    if query_length > _SHORT_QUERY_CHARS:
        return ComplexityLevel.MID
    return ComplexityLevel.LOW


class AdaptiveHopManager:
    """
    Manages adaptive agent selection based on query complexity and system state.

    This class analyzes incoming queries and determines the optimal agent and
    configuration to use, considering:
    - Query complexity (Low/Mid/High)
    - System resources (CPU, memory)
    - Historical performance
    - Confidence requirements
    """

    def __init__(
        self,
        llm: Any,
        config: AdaptiveConfig | None = None,
        system_monitor: Any | None = None,
        performance_tracker: Any | None = None
    ):
        """
        Initialize the adaptive hop manager.

        Args:
            llm: Language model for complexity analysis
            config: Adaptive configuration settings
            system_monitor: System resource monitor (optional)
            performance_tracker: Performance tracking system (optional)
        """
        self.llm = llm
        self.config = config or AdaptiveConfig()
        self.system_monitor = system_monitor
        self.performance_tracker = performance_tracker

        logger.info("AdaptiveHopManager initialized")

    def analyze_query_complexity(self, query: str) -> tuple[ComplexityLevel, dict[str, Any]]:
        """
        Analyze query complexity using multi-factor analysis.

        Args:
            query: User query string

        Returns:
            Tuple of (complexity_level, analysis_metadata)
        """
        query_length = len(query)
        metadata = {
            "query_length": query_length,
            "factors": [f"length: {_length_bucket(query_length)}"]
        }

        has_multi_parts = _contains_any_word(query, MULTI_PART_INDICATORS)
        if has_multi_parts:
            metadata["factors"].append("multi_part: yes")

        has_temporal = _contains_any_word(query, TEMPORAL_INDICATORS)
        if has_temporal:
            metadata["factors"].append("temporal: yes")

        # An explicit request to look something up on the web must use tools,
        # so it can never be classified below MID (see floor below).
        has_search_intent = _contains_any_word(query, SEARCH_INTENT_INDICATORS)
        if has_search_intent:
            metadata["factors"].append("search_intent: yes")

        try:
            complexity, llm_decision = self._classify_with_llm(query)
            metadata["llm_classification"] = llm_decision
        except Exception as e:
            logger.warning(f"LLM complexity analysis failed: {e}")
            complexity = _heuristic_complexity(query_length, has_multi_parts, has_temporal)
            metadata["fallback"] = "heuristic"

        # Floor: an explicit web-search request must use tools. A LOW classification
        # routes to SearchAgent *without* tools (context-only), which silently drops
        # the web search the user explicitly asked for — so raise LOW to MID here.
        if has_search_intent and complexity == ComplexityLevel.LOW:
            complexity = ComplexityLevel.MID
            metadata["search_intent_floor"] = "low->mid"

        # Questions about the user's own documents are answered by rag_search in
        # the SearchAgent; the multi-hop agent would search the web instead
        # (also never escalated to it, see should_escalate).
        if mentions_local_documents(query.lower()):
            metadata["local_documents"] = True
            if complexity == ComplexityLevel.HIGH:
                complexity = ComplexityLevel.MID
                metadata["local_documents_cap"] = "high->mid"

        logger.info(f"Query complexity: {complexity.value} | Factors: {metadata['factors']}")
        return complexity, metadata

    def _classify_with_llm(self, query: str) -> tuple[ComplexityLevel, str]:
        """Ask the LLM for LOW/MID/HIGH; return (level, raw decision). Raises on LLM failure."""
        llm_decision = self.llm.generate(
            prompt=COMPLEXITY_PROMPT_TEMPLATE.format(query=query),
            system_prompt="You are a query complexity classifier.",
            temperature=0.0,  # deterministic routing — do not inherit chat temperature
            purpose="decision",
            max_tokens=8,
        ).strip().upper()

        # Whole words: "BELOW" or "FOLLOW" must not read as LOW
        if re.search(r"\bLOW\b", llm_decision):
            return ComplexityLevel.LOW, llm_decision
        if re.search(r"\bHIGH\b", llm_decision):
            return ComplexityLevel.HIGH, llm_decision
        return ComplexityLevel.MID, llm_decision

    def check_resource_constraints(self) -> dict[str, Any]:
        """
        Check system resource constraints.

        Returns:
            Dictionary with resource status and recommendations
        """
        if not self.config.enable_resource_monitoring or not self.system_monitor:
            return {
                "constrained": False,
                "reason": "monitoring_disabled"
            }

        try:
            metrics = self.system_monitor.get_latest_metrics()
            if not metrics:
                return {"constrained": False, "reason": "no_metrics"}

            cpu_high = metrics.cpu_percent > self.config.cpu_threshold_high
            memory_high = metrics.memory_percent > self.config.memory_threshold_high

            if cpu_high or memory_high:
                return {
                    "constrained": True,
                    "cpu_percent": metrics.cpu_percent,
                    "memory_percent": metrics.memory_percent,
                    "recommendation": "use_lighter_agent"
                }

            return {
                "constrained": False,
                "cpu_percent": metrics.cpu_percent,
                "memory_percent": metrics.memory_percent
            }

        except Exception as e:
            logger.warning(f"Resource check failed: {e}")
            return {"constrained": False, "reason": "check_failed"}

    def decide_agent_strategy(
        self,
        query: str,
        force_complexity: ComplexityLevel | None = None
    ) -> dict[str, Any]:
        """
        Decide optimal agent strategy based on all factors.

        Args:
            query: User query
            force_complexity: Override complexity detection (optional)

        Returns:
            Strategy dictionary with agent selection and configuration
        """
        # Step 1: Analyze query complexity
        if force_complexity:
            complexity = force_complexity
            complexity_metadata = {"forced": True}
        else:
            complexity, complexity_metadata = self.analyze_query_complexity(query)

        # Step 2: Check resource constraints
        resource_status = self.check_resource_constraints()

        # Step 3: Determine agent and configuration
        strategy = {
            "complexity": complexity.value,
            "complexity_metadata": complexity_metadata,
            "resource_status": resource_status,
            "agent_type": None,
            "use_multihop": False,
            "use_tools": True,
            "max_hops": 3,
            "confidence_threshold": 0.7,
            "reasoning": []
        }

        # Apply resource-based degradation if needed
        resource_constrained = resource_status.get("constrained", False)
        if resource_constrained and self.config.fallback_on_resource_constraint:
            strategy["reasoning"].append("Resource constrained - downgrading complexity")
            if complexity == ComplexityLevel.HIGH:
                complexity = ComplexityLevel.MID
                strategy["complexity"] = complexity.value
                strategy["degraded"] = True

        self._select_agent(strategy, complexity, resource_constrained)

        logger.info(f"Agent strategy: {strategy['agent_type']} | Reasoning: {' | '.join(strategy['reasoning'])}")
        return strategy

    def _select_agent(self, strategy: dict[str, Any], complexity: ComplexityLevel,
                      resource_constrained: bool) -> None:
        """Fill agent type, tool use and hop budget into *strategy* for *complexity*."""
        if complexity == ComplexityLevel.LOW:
            strategy.update(agent_type=SEARCH_AGENT, use_multihop=False,
                            use_tools=False,  # Context-only mode
                            max_hops=self.config.max_hops_low)
            strategy["reasoning"].append("Low complexity: SearchAgent without tools")
        elif complexity == ComplexityLevel.MID:
            strategy.update(agent_type=SEARCH_AGENT, use_multihop=False, use_tools=True,
                            max_hops=self.config.max_hops_mid)
            strategy["reasoning"].append("Mid complexity: SearchAgent with web tools")
        elif resource_constrained:
            strategy.update(agent_type=MULTIHOP_AGENT, use_multihop=True, use_tools=True,
                            max_hops=self.config.degraded_mode_max_hops)
            strategy["reasoning"].append(f"High complexity with resource constraints: {strategy['max_hops']} hops")
        else:
            strategy.update(agent_type=MULTIHOP_AGENT, use_multihop=True, use_tools=True,
                            max_hops=self.config.max_hops_high)
            strategy["reasoning"].append(f"High complexity: MultiHop with {strategy['max_hops']} hops")

    def search_fallback_strategy(self, strategy: dict[str, Any]) -> dict[str, Any]:
        """Describe the actual fallback without rerunning classification or resource checks."""
        fallback = {
            **strategy,
            "complexity": ComplexityLevel.MID.value,
            "reasoning": [*strategy["reasoning"], "MultiHop could not provide an answer"],
        }
        self._select_agent(fallback, ComplexityLevel.MID, resource_constrained=False)
        return fallback

    def should_escalate(
        self,
        current_strategy: dict[str, Any],
        confidence: float | None = None,
        attempt_count: int = 1
    ) -> tuple[bool, dict[str, Any] | None]:
        """
        Determine if query should be escalated to more complex agent.

        Args:
            current_strategy: Current agent strategy
            confidence: Confidence score from previous attempt (0-1)
            attempt_count: Number of attempts made

        Returns:
            Tuple of (should_escalate, new_strategy)
        """
        if not self.config.enable_confidence_escalation:
            return False, None

        # Don't escalate if already at highest complexity
        if current_strategy["agent_type"] == MULTIHOP_AGENT:
            logger.info("Already at highest complexity - no escalation")
            return False, None

        # Don't escalate if too many attempts
        if attempt_count > _MAX_ESCALATION_ATTEMPTS:
            logger.info("Max escalation attempts reached")
            return False, None

        # Escalate only if confidence is too low
        if confidence is None or confidence >= self.config.confidence_low:
            return False, None
        reason = f"Low confidence ({confidence:.2f})"

        # Determine new complexity level
        current_complexity = ComplexityLevel(current_strategy["complexity"])
        if current_complexity == ComplexityLevel.LOW:
            new_complexity = ComplexityLevel.MID
        elif current_strategy.get("complexity_metadata", {}).get("local_documents"):
            # The multi-hop agent searches the web; it cannot do better than
            # rag_search on the user's own documents and costs minutes.
            logger.info("Local-document question - no escalation to MultiHop")
            return False, None
        else:
            new_complexity = ComplexityLevel.HIGH

        logger.info(f"Escalating: {reason} | {current_complexity.value} -> {new_complexity.value}")

        # Generate new strategy - use empty query since we're forcing complexity
        new_strategy = self.decide_agent_strategy("", force_complexity=new_complexity)
        if (
            new_strategy["agent_type"] == current_strategy["agent_type"]
            and new_strategy["use_tools"] == current_strategy.get("use_tools")
            and new_strategy["max_hops"] == current_strategy.get("max_hops")
        ):
            logger.info("Resource constraints prevent a stronger strategy")
            return False, None
        # The new strategy was built from an empty query: carry the query facts
        # over, or a LOW->MID step forgets "local_documents" and the next
        # escalation sends a document question to the web multi-hop agent.
        if current_strategy.get("complexity_metadata", {}).get("local_documents"):
            new_strategy["complexity_metadata"]["local_documents"] = True
        new_strategy["escalation_reason"] = reason
        new_strategy["attempt"] = attempt_count + 1

        return True, new_strategy

    def get_stats(self) -> dict[str, Any]:
        """
        Get statistics about agent selection decisions.

        Returns:
            Statistics dictionary
        """
        stats = {
            "config": {
                "resource_monitoring": self.config.enable_resource_monitoring,
                "confidence_escalation": self.config.enable_confidence_escalation,
                "max_hops": {
                    "low": self.config.max_hops_low,
                    "mid": self.config.max_hops_mid,
                    "high": self.config.max_hops_high
                }
            }
        }

        if self.system_monitor:
            try:
                metrics = self.system_monitor.get_latest_metrics()
                if metrics:
                    stats["current_resources"] = {
                        "cpu_percent": metrics.cpu_percent,
                        "memory_percent": metrics.memory_percent
                    }
            except Exception as e:
                logger.warning(f"Failed to get resource stats: {e}")

        return stats
