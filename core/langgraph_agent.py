"""LangGraph-based agent for multi-hop reasoning and complex query handling."""
import logging
import re
from enum import Enum
from typing import Any, TypedDict

from langgraph.graph import END, StateGraph

from core.cloud_llm_client import create_llm_client_from_config
from core.model_registry import DEFAULT_OLLAMA_MODEL
from core.plugins.routing import consult_plugin_tools
from core.prompt_budget import compute_token_budgets
from tools.tool_registry import ToolRegistry
from utils.text_cleaner import get_text_cleaner

logger = logging.getLogger("crawllama")

# Tokens kept free for prompt framing and the question text
_PROMPT_OVERHEAD_TOKENS = 200
# Output budgets of the short helper calls (analysis/critique, follow-up query)
_DECISION_MAX_TOKENS = 200
_FOLLOWUP_QUERY_MAX_TOKENS = 48


class ReasoningState(TypedDict):
    """State for the reasoning graph.

    NOTE: deliberately no ``Annotated[..., operator.add]`` reducers. The nodes
    append to these lists in place and return the FULL state; with an
    add-reducer LangGraph would concatenate the returned (already-updated)
    list back onto the channel, duplicating context/queries/path on every hop.
    """
    query: str
    context: list[str]
    current_step: int
    max_steps: int
    needs_more_info: bool
    answer: str | None
    search_queries: list[str]
    confidence: float
    reasoning_path: list[str]


def _parse_marker_flag(text: str, marker: str, default: bool) -> bool:
    """Read a YES/NO marker line (``MARKER: YES``) from LLM output."""
    # Case-insensitive: "Complete: no" must not fall back to the default.
    upper = text.upper()
    marker = marker.upper()
    if marker not in upper:
        return default
    return re.search(r"\bYES\b", upper.split(marker, 1)[1].split("\n", 1)[0]) is not None


def _parse_marker_score(text: str, marker: str, default: float) -> float:
    """Read a 0-100 score line (``MARKER: 85``) from LLM output as 0.0-1.0.

    Accepts "85", "85/100", "8.5/10" and "0.85"; the result is clamped to 0-1.
    """
    upper = text.upper()
    marker = marker.upper()
    if marker not in upper:
        return default
    raw = upper.split(marker, 1)[1].split("\n", 1)[0]
    match = re.search(r"(\d+(?:\.\d+)?)(?:\s*/\s*(\d+(?:\.\d+)?))?", raw)
    if not match:
        return default
    value = float(match.group(1))
    if match.group(2) and float(match.group(2)) > 0:
        value /= float(match.group(2))
    elif value > 1:
        value /= 100.0
    return max(0.0, min(1.0, value))


class NodeType(str, Enum):
    """Types of reasoning nodes."""
    ROUTER = "router"
    INITIAL_SEARCH = "initial_search"
    ANALYZE = "analyze"
    FOLLOW_UP = "follow_up"
    SYNTHESIZE = "synthesize"
    CRITIQUE = "critique"
    END = "end"


class MultiHopReasoningAgent:
    """Agent with multi-hop reasoning capabilities using LangGraph."""

    # Hard ceiling on reasoning hops. Each hop fires a live web search plus a
    # full synthesis pass, so an unbounded (client-supplied) value is a
    # resource/cost amplification vector. Requests above this are clamped.
    MAX_HOPS_CEILING = 10

    def __init__(
        self,
        config: dict[str, Any],
        max_hops: int = 3,
        confidence_threshold: float = 0.7,
        enable_critique: bool = True
    ):
        """
        Initialize multi-hop reasoning agent.

        Args:
            config: Configuration dictionary
            max_hops: Maximum number of reasoning hops
            confidence_threshold: Minimum confidence to stop reasoning
            enable_critique: Enable self-critique loop
        """
        self.config = config
        # Clamp to a sane range to bound cost regardless of caller input.
        self.max_hops = self._clamp_hops(max_hops)
        if self.max_hops != max_hops:
            logger.warning(
                "max_hops=%s clamped to %d (allowed range 1-%d)",
                max_hops, self.max_hops, self.MAX_HOPS_CEILING,
            )
        self.confidence_threshold = confidence_threshold
        self.enable_critique = enable_critique

        llm_config = config.get("llm", {})
        self.provider = llm_config.get("provider", "ollama")
        self._init_llm_client(llm_config)

        rag_config = config.get("rag", {})
        self.tool_registry = ToolRegistry(
            rag_enabled=rag_config.get("enabled", True),
            config=config
        )

        self.graph = self._build_graph()
        self.max_context_tokens = self._compute_context_budget()

        logger.info("Multi-hop agent initialized (max_hops=%s, critique=%s)", max_hops, enable_critique)  # lgtm[py/log-injection] - parameterized logging; false positive

    @classmethod
    def _clamp_hops(cls, max_hops: int) -> int:
        """Limit a hop count to 1..MAX_HOPS_CEILING."""
        return max(1, min(int(max_hops), cls.MAX_HOPS_CEILING))

    def _web_search_tool(self):
        """The registry's web search tool, or None if web search is unavailable."""
        return next((t for t in self.tool_registry.get_tools() if t.name == "web_search"), None)

    def _init_llm_client(self, llm_config: dict[str, Any]) -> None:
        """Create the LLM client and set context window, response reserve and text cleaner."""
        model_name = llm_config.get("model", DEFAULT_OLLAMA_MODEL)
        self.context_window, safe_llm_max_tokens, self._response_reserve = compute_token_budgets(
            llm_config, self.provider, model_name
        )
        self.text_cleaner = get_text_cleaner(model_name)

        self.llm = create_llm_client_from_config(
            llm_config,
            model=model_name,
            max_tokens=safe_llm_max_tokens,
            context_window=self.context_window,
        )

    def _compute_context_budget(self) -> int:
        """Compute the max prompt-context tokens, reserving room for the response."""
        return max(0, self.context_window - self._response_reserve - _PROMPT_OVERHEAD_TOKENS)

    def _truncate_context(self, context_items: list, max_tokens: int | None = None) -> str:
        """
        Intelligently truncate context to fit within token limits.
        
        Always respects the configured context budget.
        
        Args:
            context_items: List of context strings
            max_tokens: Maximum tokens (defaults to max_context_tokens)
            
        Returns:
            Truncated context string
        """
        full_context = "\n\n".join(context_items)
        max_tokens = max_tokens if max_tokens is not None else self.max_context_tokens

        if self.text_cleaner.estimate_tokens(full_context) <= max_tokens:
            return full_context

        truncated = self.text_cleaner.truncate_by_tokens(full_context, max_tokens)
        logger.info(
            "Context truncated to fit budget: tokens=%d",
            max_tokens,
        )
        return truncated

    def _build_graph(self) -> StateGraph:
        """
        Build the LangGraph workflow for multi-hop reasoning.

        Returns:
            Compiled StateGraph
        """
        workflow = StateGraph(ReasoningState)

        # Add nodes
        workflow.add_node(NodeType.ROUTER, self._router_node)
        workflow.add_node(NodeType.INITIAL_SEARCH, self._initial_search_node)
        workflow.add_node(NodeType.ANALYZE, self._analyze_node)
        workflow.add_node(NodeType.FOLLOW_UP, self._follow_up_node)
        workflow.add_node(NodeType.SYNTHESIZE, self._synthesize_node)

        if self.enable_critique:
            workflow.add_node(NodeType.CRITIQUE, self._critique_node)

        # Define edges
        workflow.set_entry_point(NodeType.ROUTER)

        # Router decides: simple query -> initial_search, complex -> initial_search
        workflow.add_edge(NodeType.ROUTER, NodeType.INITIAL_SEARCH)

        # Initial search -> analyze
        workflow.add_edge(NodeType.INITIAL_SEARCH, NodeType.ANALYZE)

        # Analyze decides: needs_more_info -> follow_up, else -> synthesize
        workflow.add_conditional_edges(
            NodeType.ANALYZE,
            self._should_continue_search,
            {
                "continue": NodeType.FOLLOW_UP,
                "synthesize": NodeType.SYNTHESIZE
            }
        )

        # Follow-up -> analyze (loop for multi-hop)
        workflow.add_edge(NodeType.FOLLOW_UP, NodeType.ANALYZE)

        # Synthesize -> critique or end
        if self.enable_critique:
            workflow.add_edge(NodeType.SYNTHESIZE, NodeType.CRITIQUE)

            # Critique decides: good -> END, needs_improvement -> follow_up
            workflow.add_conditional_edges(
                NodeType.CRITIQUE,
                self._should_improve,
                {
                    "improve": NodeType.FOLLOW_UP,
                    "end": END
                }
            )
        else:
            workflow.add_edge(NodeType.SYNTHESIZE, END)

        return workflow.compile()

    def _router_node(self, state: ReasoningState) -> ReasoningState:
        """Entry node: reset the step counter.

        It used to ask the LLM for SIMPLE/COMPLEX, but both answers led to the
        same next node, so that call only cost a full LLM round trip per query.
        """
        state["reasoning_path"].append("Router: starting multi-hop search")
        state["current_step"] = 0
        return state

    def _initial_search_node(self, state: ReasoningState) -> ReasoningState:
        """
        Perform initial information search.

        Args:
            state: Current reasoning state

        Returns:
            Updated state with search results
        """
        query = state["query"]
        logger.info("Starting initial search")

        web_search = self._web_search_tool()

        if web_search:
            search_result = web_search.func(query)
            state["context"].append(f"Initial search: {search_result}")
            state["search_queries"].append(query)
        else:
            state["context"].append("Initial search: No web search tool available")

        # Loaded plugin tools (one short decision; no LLM call when none are loaded)
        plugin_result = consult_plugin_tools(self.llm.generate, query)
        if plugin_result:
            tool_name, output = plugin_result
            state["context"].append(f"Plugin tool {tool_name}: {output}")
            state["reasoning_path"].append(f"Consulted plugin tool '{tool_name}'")

        state["current_step"] += 1
        state["reasoning_path"].append(f"Step {state['current_step']}: Initial search completed")

        return state

    def _analyze_node(self, state: ReasoningState) -> ReasoningState:
        """
        Analyze gathered information and decide if more info is needed.

        Args:
            state: Current reasoning state

        Returns:
            Updated state with analysis
        """
        query = state["query"]
        # Truncate context to prevent token limit errors
        context = self._truncate_context(state["context"])

        logger.info(f"Analyzing information (step {state['current_step']})")

        # Generate analysis
        analysis_prompt = f"""Question: {query}

Available information:
{context}

Analyze:
1. Can the question be fully answered with this information?
2. What information is still missing?
3. Rate your confidence (0-100%)

Respond in format:
COMPLETE: YES/NO
MISSING_INFO: [what's missing]
CONFIDENCE: [0-100]"""

        analysis = self.llm.generate(analysis_prompt, purpose="decision", max_tokens=_DECISION_MAX_TOKENS)
        state["reasoning_path"].append(f"Analysis: {analysis[:200]}...")

        # Parse analysis. SECURITY/cost: if the model's COMPLETE marker is
        # missing/unparseable, fail safe toward STOPPING rather than burning
        # another hop (each hop is a live search + synthesis).
        if "COMPLETE:" not in analysis.upper():  # same test as _parse_marker_flag
            logger.warning("Analysis missing COMPLETE marker; stopping to bound cost")
        is_complete = _parse_marker_flag(analysis, "COMPLETE:", default=True)
        confidence = _parse_marker_score(analysis, "CONFIDENCE:", default=0.5)

        state["confidence"] = confidence
        state["needs_more_info"] = not is_complete and state["current_step"] < state["max_steps"]

        logger.info(f"Analysis complete: complete={is_complete}, confidence={confidence:.2f}")

        return state

    def _should_continue_search(self, state: ReasoningState) -> str:
        """
        Decide if more information gathering is needed.

        Args:
            state: Current reasoning state

        Returns:
            Next node: "continue" or "synthesize"
        """
        if state["needs_more_info"] and state["current_step"] < state["max_steps"]:
            return "continue"
        return "synthesize"

    def _follow_up_node(self, state: ReasoningState) -> ReasoningState:
        """
        Perform follow-up search based on missing information.

        Args:
            state: Current reasoning state

        Returns:
            Updated state with additional information
        """
        logger.info(f"Follow-up search (step {state['current_step']})")

        # Generate follow-up query
        context = "\n".join(state["context"][-2:])  # Last 2 context items

        followup_prompt = f"""Original question: {state['query']}

Previous information:
{context}

Generate a specific follow-up search query to find missing information.
Respond only with the search query."""

        followup_query = self.llm.generate(
            followup_prompt, purpose="decision", max_tokens=_FOLLOWUP_QUERY_MAX_TOKENS
        ).strip()

        web_search = self._web_search_tool()

        if web_search and followup_query:
            search_result = web_search.func(followup_query)
            state["context"].append(f"Follow-up search: {search_result}")
            state["search_queries"].append(followup_query)

        state["current_step"] += 1
        state["reasoning_path"].append(f"Step {state['current_step']}: Follow-up search for '{followup_query[:50]}...'")

        return state

    def _synthesize_node(self, state: ReasoningState) -> ReasoningState:
        """
        Synthesize final answer from all gathered information.

        Args:
            state: Current reasoning state

        Returns:
            Updated state with final answer
        """
        logger.info("Synthesizing final answer")

        query = state["query"]
        # Intelligently truncate context to prevent token limit errors
        context = self._truncate_context(state["context"])

        synthesis_prompt = f"""Question: {query}

Collected information from {len(state['search_queries'])} searches:
{context}

Synthesize a comprehensive, precise answer to the original question.
Use all available information and structure the answer clearly.
Cite relevant sources."""

        answer = self.llm.generate(synthesis_prompt)
        state["answer"] = answer

        state["reasoning_path"].append(f"Synthesis: Generated answer ({len(answer)} chars)")

        return state

    def _critique_node(self, state: ReasoningState) -> ReasoningState:
        """
        Self-critique the generated answer.

        Args:
            state: Current reasoning state

        Returns:
            Updated state with critique
        """
        logger.info("Critiquing answer")

        critique_prompt = f"""Question: {state['query']}

Generated answer:
{state['answer']}

Critical evaluation:
1. Does the answer fully address the question? (YES/NO)
2. Is the information correct and consistent?
3. Are important aspects missing?
4. Quality score (0-100)

Respond in format:
COMPLETE: YES/NO
QUALITY: [0-100]
IMPROVEMENT: [what's missing]"""

        critique = self.llm.generate(critique_prompt, purpose="decision", max_tokens=_DECISION_MAX_TOKENS)

        # Parse critique
        is_good = _parse_marker_flag(critique, "COMPLETE:", default=True)
        quality = _parse_marker_score(critique, "QUALITY:", default=state["confidence"])

        state["confidence"] = quality
        state["needs_more_info"] = not is_good and state["current_step"] < state["max_steps"]

        state["reasoning_path"].append(f"Critique: Quality={quality:.2f}, Complete={is_good}")

        return state

    def _should_improve(self, state: ReasoningState) -> str:
        """
        Decide if answer needs improvement.

        Args:
            state: Current reasoning state

        Returns:
            Next node: "improve" or "end"
        """
        if (state["confidence"] < self.confidence_threshold and
            state["current_step"] < state["max_steps"] and
            state.get("needs_more_info", False)):
            return "improve"
        return "end"

    def query(self, user_query: str, max_hops: int | None = None) -> dict[str, Any]:
        """
        Process query with multi-hop reasoning.

        Args:
            user_query: User's question
            max_hops: Hop limit for this query (default: the agent's
                configured limit; clamped to 1..MAX_HOPS_CEILING)

        Returns:
            Dictionary with answer, reasoning path, and metadata
        """
        logger.info("Processing multi-hop query")

        # Initialize state
        initial_state: ReasoningState = {
            "query": user_query,
            "context": [],
            "current_step": 0,
            "max_steps": self._clamp_hops(max_hops) if max_hops else self.max_hops,
            "needs_more_info": True,
            "answer": None,
            "search_queries": [],
            "confidence": 0.0,
            "reasoning_path": []
        }

        # Run graph
        try:
            final_state = self.graph.invoke(initial_state)

            return {
                "answer": final_state.get("answer", "No answer generated"),
                "confidence": final_state.get("confidence", 0.0),
                "steps": final_state.get("current_step", 0),
                "search_queries": final_state.get("search_queries", []),
                "reasoning_path": final_state.get("reasoning_path", [])
            }

        except Exception as e:
            logger.error(f"Multi-hop reasoning failed: {e}")
            return {
                "answer": f"Error during reasoning: {e}",
                "confidence": 0.0,
                "steps": 0,
                "search_queries": [],
                "reasoning_path": [f"Error: {e}"]
            }


# Standard tuning shared by every entry point (CLI and API) so they reason
# identically. Change here, not in the callers.
DEFAULT_MAX_HOPS = 3
DEFAULT_CONFIDENCE_THRESHOLD = 0.7


def create_multihop_agent(config: dict[str, Any]) -> MultiHopReasoningAgent:
    """Build a multi-hop agent with the standard defaults."""
    return MultiHopReasoningAgent(
        config=config,
        max_hops=DEFAULT_MAX_HOPS,
        confidence_threshold=DEFAULT_CONFIDENCE_THRESHOLD,
    )
