"""LangGraph-based agent for multi-hop reasoning and complex query handling."""
import logging
from enum import Enum
from typing import Any, TypedDict

from langgraph.graph import END, StateGraph
from langgraph.graph.state import CompiledStateGraph

from core.agent.answers import is_usable_answer, multihop_failure
from core.agent.followups import has_reference
from core.agent.multihop_search import (
    followup_query,
    is_same_question,
    numbered_evidence,
    question_with_topic,
    search_evidence,
    standalone_prompt,
    standalone_question,
    web_search_refusal,
)
from core.agent.result_formatting import format_source_urls
from core.agent_runtime import close_clients
from core.cloud_llm_client import apply_hallucination_config, create_budgeted_llm_client
from core.decision_markers import marker_line as _marker_line
from core.decision_markers import parse_marker_flag as _parse_marker_flag
from core.decision_markers import parse_marker_score as _parse_marker_score
from core.plugins.routing import consult_plugin_tools
from core.robustness import normalize_query_text
from tools.tool_registry import ToolRegistry
from tools.web_search import collect_results
from utils.content_sanitizer import EXTERNAL_CONTENT_INSTRUCTION
from utils.text_cleaner import get_text_cleaner

logger = logging.getLogger("crawllama")

# Tokens kept free for prompt framing and the question text
_PROMPT_OVERHEAD_TOKENS = 200
# Output budgets of the short helper calls (analysis/critique, follow-up query)
_DECISION_MAX_TOKENS = 200
_FOLLOWUP_QUERY_MAX_TOKENS = 48
_STANDALONE_MAX_TOKENS = 160


def _require_generation(value: object) -> str:
    """Reject missing text and provider failure notices before reusing them."""
    if not is_usable_answer(value):
        raise ValueError("Invalid multi-hop model output")
    return value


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
    search_exhausted: bool
    answer: str | None
    search_queries: list[str]
    sources: list[dict[str, str]]
    confidence: float
    reasoning_path: list[str]


class NodeType(str, Enum):
    """Types of reasoning nodes."""
    ROUTER = "router"
    INITIAL_SEARCH = "initial_search"
    ANALYZE = "analyze"
    FOLLOW_UP = "follow_up"
    SYNTHESIZE = "synthesize"
    CRITIQUE = "critique"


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

        self.llm, self.provider, model_name, self.context_window, self._response_reserve = (
            create_budgeted_llm_client(config.get("llm", {}))
        )
        try:
            apply_hallucination_config(self.llm, config)
            self.text_cleaner = get_text_cleaner(model_name)
            rag_config = config.get("rag", {})
            self.tool_registry = ToolRegistry(
                rag_enabled=rag_config.get("enabled", True),
                config=config,
            )
            self.graph = self._build_graph()
            self.max_context_tokens = self._compute_context_budget()
        except BaseException:
            close_clients(self.llm, getattr(self, "tool_registry", None))
            raise

        logger.info("Multi-hop agent initialized (max_hops=%s, critique=%s)", max_hops, enable_critique)  # lgtm[py/log-injection] - parameterized logging; false positive

    @classmethod
    def _clamp_hops(cls, max_hops: int) -> int:
        """Limit a hop count to 1..MAX_HOPS_CEILING."""
        return max(1, min(int(max_hops), cls.MAX_HOPS_CEILING))

    def _generate(self, prompt: str, **kwargs: Any) -> str:
        """Generate text; only a helper decision may be empty.

        Thinking models can spend the whole budget of a decision and return
        nothing. Every caller treats "" as "stop searching". Failing the whole
        graph instead would throw away the evidence already collected.
        """
        reply = self.llm.generate(prompt, **kwargs)
        if kwargs.get("purpose") == "decision" and isinstance(reply, str) and not reply.strip():
            logger.warning("The model returned an empty decision")
            return ""
        return _require_generation(reply)

    def _web_search_tool(self):
        """The registry's web search tool, or None if web search is unavailable."""
        return next((t for t in self.tool_registry.get_tools() if t.name == "web_search"), None)

    def _search_into_state(self, state: ReasoningState, query: str, label: str) -> bool:
        """Record only successful searches as sources for synthesis."""
        web_search = self._web_search_tool()
        if web_search is None:
            return False
        with collect_results() as hits:
            evidence = search_evidence(web_search.func(query))
        if evidence is None:
            return False
        evidence = numbered_evidence(hits, state.setdefault("sources", [])) or evidence
        state["context"].append(f"{label}: {evidence}")
        state["search_queries"].append(query)
        return True

    @staticmethod
    def _has_steps_left(state: ReasoningState) -> bool:
        return not state.get("search_exhausted", False) and state["current_step"] < state["max_steps"]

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

    def _build_graph(self) -> CompiledStateGraph:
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

        workflow.add_conditional_edges(
            NodeType.FOLLOW_UP,
            self._after_follow_up,
            {"analyze": NodeType.ANALYZE, "synthesize": NodeType.SYNTHESIZE, "end": END},
        )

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

        found = self._search_into_state(state, query, "Initial search")

        # Loaded plugin tools (one short decision; no LLM call when none are loaded)
        plugin_result = consult_plugin_tools(self.llm.generate, query)
        if plugin_result:
            tool_name, output = plugin_result
            state["context"].append(f"Plugin tool {tool_name}: {output}")
            state["reasoning_path"].append(f"Consulted plugin tool '{tool_name}'")

        if not found:
            if not plugin_result:
                raise ValueError("No initial search evidence")
            state["search_exhausted"] = True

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
        analysis_prompt = f"""{EXTERNAL_CONTENT_INSTRUCTION}

Question: {query}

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

        analysis = self._generate(analysis_prompt, purpose="decision", max_tokens=_DECISION_MAX_TOKENS)
        state["reasoning_path"].append(f"Analysis: {analysis[:200]}...")

        # Parse analysis. SECURITY/cost: if the model's COMPLETE marker is
        # missing/unparseable, fail safe toward STOPPING rather than burning
        # another hop (each hop is a live search + synthesis).
        if _marker_line(analysis, "COMPLETE:") is None:
            logger.warning("Analysis missing COMPLETE marker; stopping to bound cost")
        is_complete = _parse_marker_flag(analysis, "COMPLETE:", default=True)
        confidence = _parse_marker_score(analysis, "CONFIDENCE:", default=0.5)

        state["confidence"] = confidence
        state["needs_more_info"] = not is_complete and self._has_steps_left(state)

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
        if state["needs_more_info"] and self._has_steps_left(state):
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
        context = self._truncate_context(state["context"][-2:])

        followup_prompt = f"""{EXTERNAL_CONTENT_INSTRUCTION}

Original question: {state['query']}

Previous information:
{context}

Generate a specific follow-up search query to find missing information.
Respond only with the search query."""

        reply = self._generate(followup_prompt, purpose="decision", max_tokens=_FOLLOWUP_QUERY_MAX_TOKENS)
        query = followup_query(reply, state["search_queries"])
        if not query or not self._search_into_state(state, query, "Follow-up search"):
            state["search_exhausted"] = True
            state["needs_more_info"] = False
            state["reasoning_path"].append("Follow-up stopped without new evidence")
            return state

        state["current_step"] += 1
        state["reasoning_path"].append(f"Step {state['current_step']}: Follow-up search completed")
        return state

    @staticmethod
    def _after_follow_up(state: ReasoningState) -> str:
        """Keep a critiqued answer if nothing changed, otherwise synthesize once."""
        if not state["search_exhausted"]:
            return "analyze"
        return "end" if state["answer"] else "synthesize"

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

        citing = (
            "Cite a source by its number in square brackets, such as [1], using only the numbers above. "
            "Do not add a list of sources; it is added for you."
            if state.get("sources") else "Cite relevant sources."
        )

        synthesis_prompt = f"""{EXTERNAL_CONTENT_INSTRUCTION}

Question: {query}

Collected information from {len(state['search_queries'])} searches:
{context}

Synthesize a comprehensive, precise answer to the original question.
Use all available information and structure the answer clearly.
Answer in the language of the question.
{citing}"""

        answer = self._generate(synthesis_prompt)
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

        critique = self._generate(critique_prompt, purpose="decision", max_tokens=_DECISION_MAX_TOKENS)

        # Parse critique
        is_good = _parse_marker_flag(critique, "COMPLETE:", default=True)
        quality = _parse_marker_score(critique, "QUALITY:", default=state["confidence"])

        state["confidence"] = quality
        state["needs_more_info"] = not is_good and self._has_steps_left(state)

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
            self._has_steps_left(state) and
            state.get("needs_more_info", False)):
            return "improve"
        return "end"

    def _resolve_references(self, query: str, previous_turn: dict[str, Any]) -> str:
        """Fill in what "he" or "it" means; the graph only ever sees one question."""
        try:
            reply = self._generate(standalone_prompt(query, previous_turn), purpose="decision", max_tokens=_STANDALONE_MAX_TOKENS)
        except Exception as exc:
            logger.warning("Could not resolve the follow-up question (%s)", type(exc).__name__)
            reply = ""
        # Small models sometimes leave the "he" in, or repeat the previous question.
        if not reply or has_reference(reply) or is_same_question(reply, previous_turn.get("query")):
            reply = question_with_topic(query, previous_turn)
        return standalone_question(reply, query)

    def query(
        self, user_query: str, max_hops: int | None = None, *, previous_turn: dict[str, Any] | None = None
    ) -> dict[str, Any]:
        """
        Process query with multi-hop reasoning.

        Args:
            user_query: User's question
            max_hops: Hop limit for this query (default: the agent's
                configured limit; clamped to 1..MAX_HOPS_CEILING)
            previous_turn: Last question and answer ("query", "response") if
                this question refers to them

        Returns:
            Dictionary with answer, reasoning path, and metadata
        """
        logger.info("Processing multi-hop query")

        user_query = normalize_query_text(user_query)
        if not user_query:
            return multihop_failure("EmptyQuery")
        refusal = web_search_refusal(user_query)
        reasoning_path = []
        if previous_turn and not refusal:
            question = self._resolve_references(user_query, previous_turn)
            if question != user_query:
                user_query = question
                reasoning_path.append(f"Question with its references filled in: {question}")
                refusal = web_search_refusal(question)
        if refusal:
            reason, message = refusal
            return {
                "answer": message,
                "refused": True,
                "confidence": 1.0,
                "steps": 0,
                "search_queries": [],
                "reasoning_path": [f"Refused: {reason}"],
            }

        # Initialize state
        initial_state: ReasoningState = {
            "query": user_query,
            "context": [],
            "current_step": 0,
            "max_steps": self._clamp_hops(max_hops) if max_hops is not None else self.max_hops,
            "needs_more_info": True,
            "search_exhausted": False,
            "answer": None,
            "search_queries": [],
            "sources": [],
            "confidence": 0.0,
            "reasoning_path": reasoning_path
        }

        # Run graph
        try:
            final_state = self.graph.invoke(initial_state)
            # An interrupted graph may still contain an earlier synthesis.
            if final_state.get("error") or final_state.get("__interrupt__"):
                raise RuntimeError("Incomplete multi-hop graph run")

            sources = final_state.get("sources") or []
            return {
                "answer": _require_generation(final_state.get("answer")) + format_source_urls(sources),
                "sources": sources,
                "confidence": final_state.get("confidence", 0.0),
                "steps": final_state.get("current_step", 0),
                "search_queries": final_state.get("search_queries", []),
                "reasoning_path": final_state.get("reasoning_path", [])
            }

        except Exception as e:
            logger.error("Multi-hop reasoning failed (%s)", type(e).__name__)
            return multihop_failure(type(e).__name__)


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
