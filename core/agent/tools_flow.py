"""Tool-driven query flow for SearchAgent."""
import logging
import re
from datetime import date

from core import telemetry
from core.agent.constants import (
    INJECTION_REFUSAL_MESSAGE,
    LOCAL_DOCUMENT_KEYWORDS,
    URL_PATTERN,
    has_osint_operators,
)
from core.plugins.routing import BUILTIN_TOOL_NAMES, active_plugin_tools
from core.plugins.tools import PluginTool
from core.robustness import safe_execute

logger = logging.getLogger("crawllama")

#: only numbers, operators and the usual "was ist / what is" framing
_ARITHMETIC_ONLY = re.compile(
    r"^\s*(?:(?:was|wie\s*viel)\s+(?:ist|sind|ergibt)|what\s+is|calculate|berechne|rechne)?\s*"
    r"[\d\s.,+\-*/x×÷^()%=]+[?.!]?\s*(?:antworte nur mit der zahl\.?)?\s*$",
    re.IGNORECASE,
)
_CURRENT_INFO = re.compile(
    r"\b(aktuell\w*|neueste\w*|heute|derzeit|momentan|latest|current(?:ly)?|today|news|"
    r"nachrichten|this week|diese woche|20[2-9]\d|"
    # An age changes every year and is rarely in the previous answer: the
    # follow-up "Wie alt ist er?" was answered "not stated" without a search.
    r"wie alt|how old)\b"
)


def _parse_tool_choice(raw: str, options: list[str]) -> str | None:
    """Map a free-form one-word reply onto a tool name (None for "none")."""
    text = raw.strip().lower().replace("-", "_")
    # The first word decides: "none (no web needed)" must not match "web".
    first = re.split(r"[^a-z0-9_]+", text.lstrip("\"'`*"), maxsplit=1)[0] if text else ""
    if first in options:
        return None if first == "none" else first
    if first in ("none", "no", "no_tool", "nothing", "nein", "keins", "keine"):
        return None
    for name in options[1:]:
        if first in (name, name.split("_")[0]):
            return name
    # Whole names or whole words only: as substrings a short prefix such as
    # "os" (os_info) matched inside "choose none".
    flat = text.replace(" ", "_")
    words = set(re.findall(r"[a-z0-9]+", text))
    for name in options[1:]:
        if re.search(rf"(?<![a-z0-9]){re.escape(name)}(?![a-z0-9])", flat):
            return name
    for name in options[1:]:
        if name.split("_")[0] in words:
            return name
    if "none" in words or "no_tool" in flat:
        return None
    return "web_search"  # unparseable -> the old default (tools on)


def _with_current_year(search_query: str, user_query: str) -> str:
    """Add the current year to searches for current information ("neueste Python-Version").

    Without it the search engines rank years-old pages ("latest version is
    3.12", 2024) first and the answer goes stale.
    """
    if _CURRENT_INFO.search(user_query.lower()) and not re.search(r"\b(?:19|20)\d{2}\b", search_query):
        return f"{search_query} {date.today().year}"
    return search_query


_WIKI_KEYWORDS = ("wikipedia", "wiki", "enzyklopädie")
_WEB_SEARCH_PHRASES = (
    "suche im internet", "suche nach", "search for", "google",
    "web search", "websearch", "web-search", "find online", "search online",
    "look up online", "internet search", "web suche", "online suchen",
    "search the internet", "search in internet", "search in the internet",
    "search on the internet", "search the web", "search on the web",
)
_SEARCH_INTENT_TOKENS = ("search", "suche", "find", "lookup", "look up")
_WEB_CONTEXT_TOKENS = ("internet", "web", "online", "google", "duckduckgo", "bing")
_SEARCH_INTENT_PATTERNS = (
    re.compile(r"(?i)^\s*(?:suche(?:\s+im\s+internet|\s+online)?\s+nach)\s+(.+)$"),
    re.compile(r"(?i)^\s*(?:search\s+for|find\s+information\s+about|look\s+up|google(?:\s+for)?)\s+(.+)$"),
)
# Echoes of the extraction prompt: the LLM answered with no usable term.
_FAILED_EXTRACTION_MARKERS = (
    "search term",
    "return only",
    "actual search term",
    "how can i help",
)


class ToolsFlow:
    def __init__(self, agent):
        self.agent = agent

    def query_with_tools(self, user_query: str) -> str:
        """
        Query with tool usage (web search, RAG, etc.).

        Args:
            user_query: User's question

        Returns:
            Generated response with tool context
        """
        # Priority -1: Check for prompt injection attempts FIRST (before any tool execution)
        if self.agent._is_prompt_injection_attempt(user_query):
            logger.warning("Blocked prompt injection attempt in tool query")
            return INJECTION_REFUSAL_MESSAGE

        # Extract URLs from query
        urls = self.extract_urls_from_query(user_query)

        # Priority 0: Check for OSINT operators
        if self.check_osint_operators(user_query):
            return self.agent._handle_osint_query(user_query)

        # Priority 0.5: Company OSINT intent without explicit operators
        if self.check_company_osint_intent(user_query):
            return self.agent._handle_company_osint_query(user_query)

        # Priority 0.75: Questions about the memory store are answered from the
        # store itself, exactly as in the direct path; routing them to a tool
        # let the LLM answer "what do you remember" from web results.
        from core.agent.agent import is_memory_query  # local: agent imports this module
        if is_memory_query(user_query):
            return self.agent._get_memory_store_context()

        # Priority 1: Connection analysis (2+ URLs)
        if self.agent._is_connection_analysis(user_query) or len(urls) >= 2:
            return self.agent._handle_connection_analysis(user_query)

        # Priority 2: Single URL processing
        if len(urls) == 1:
            context = self.handle_single_url_processing(urls[0])
            return self.generate_final_answer(user_query, context)

        # Priority 3: Previous search result reference
        if self.agent._is_result_reference(user_query):
            return self.agent._handle_result_reference(user_query)

        # Priority 4: Regular tool-based query. No tool chosen (small talk,
        # knowledge, arithmetic): answer directly with the normal assistant
        # prompt and conversation context, not with an empty "use the provided
        # information" prompt.
        tool_to_use = self._decide_and_report_tool(user_query)
        if not tool_to_use:
            return self.agent._query_direct(user_query)
        context = self.execute_tool_based_query(user_query, tool_to_use)
        # Only a web search refreshes session.last_search_results; after a wiki
        # or RAG lookup those are a previous query's results and must not be
        # appended as this answer's sources.
        return self.generate_final_answer(
            user_query, context, append_sources=tool_to_use == "web_search"
        )

    def _decide_and_report_tool(self, user_query: str) -> str | PluginTool | None:
        """decide_which_tool() plus the "tool.selected" telemetry event."""
        tool = self.decide_which_tool(user_query)
        name = tool.name if isinstance(tool, PluginTool) else tool
        telemetry.emit("tool.selected", **{"gen_ai.tool.name": name or "none"})
        return tool

    def extract_urls_from_query(self, query: str) -> list:
        """Extract URLs from query string."""
        return URL_PATTERN.findall(query)

    def check_osint_operators(self, query: str) -> bool:
        """Check if query contains OSINT operators."""
        return has_osint_operators(query)

    def check_company_osint_intent(self, query: str) -> bool:
        """Check if query looks like company-focused OSINT without explicit operators."""
        if self.check_osint_operators(query):
            return False
        try:
            from core.osint.company_intel import CompanyIntelligence
            return CompanyIntelligence.is_company_intent(query)
        except Exception as e:
            logger.debug("Company intent detection failed: %s", e)
            return False

    def handle_single_url_processing(self, url: str) -> str:
        """Process single URL and return content."""
        logger.info("URL detected")
        read_page_tool = self._find_tool("read_page")
        if read_page_tool:
            logger.info("Using read_page tool")
            telemetry.emit("tool.selected", **{"gen_ai.tool.name": "read_page"})
            return read_page_tool.func(url)
        return ""

    def execute_tool_based_query(self, user_query: str, tool_to_use: str | PluginTool | None = None) -> str:
        """
        Execute tool-based query flow.

        Steps:
        1. Decide which tool to use
        2. Extract search query
        3. Execute tool
        4. Return context
        """
        if tool_to_use is None:
            tool_to_use = self._decide_and_report_tool(user_query)

        if not tool_to_use:
            return ""

        search_query = self.extract_search_query(user_query)
        if tool_to_use == "web_search":
            search_query = _with_current_year(search_query, user_query)

        return self.execute_selected_tool(tool_to_use, search_query, user_query)

    def decide_which_tool(self, user_query: str) -> str | PluginTool | None:
        """
        Decide which tool to use for the query.

        Clear cases are decided without the LLM (explicit web intent, Wikipedia
        or local-document wording, current-events wording, pure arithmetic);
        everything else takes ONE short LLM decision that may also answer
        "none".

        Returns:
            Built-in name, selected plugin tool, or None if no tool is needed
        """
        decided, tool = self._decide_tool_by_wording(user_query)
        if decided:
            return tool

        # Truncate query for the decision prompt to avoid oversized context
        decision_query = self.agent.context_manager.truncate(user_query, max_tokens=500)
        options = ["none", "web_search", "wiki_lookup"] + (["rag_search"] if self._has_rag_tool() else [])
        plugin_tools = self._plugin_tools()
        options += [tool.name for tool in plugin_tools]
        decision_prompt = self._build_tool_decision_prompt(decision_query, options, plugin_tools)

        success, raw = safe_execute(
            lambda: self.agent.llm.generate(
                prompt=decision_prompt,
                system_prompt="You are a tool router. Answer with one tool name only.",
                purpose="decision",
                max_tokens=12,
            ).strip().lower(),
            log_error=False
        )
        if not success:
            logger.warning("LLM tool selection failed, falling back to web search")
            return "web_search"

        logger.info("Completed LLM tool selection")
        tool = _parse_tool_choice(raw, options)
        return next((candidate for candidate in plugin_tools if candidate.name == tool), tool)

    def _decide_tool_by_wording(self, user_query: str) -> tuple[bool, str | None]:
        """Decide clear cases without the LLM.

        Returns ``(decided, tool)``; ``(True, None)`` means "no tool needed",
        ``(False, None)`` leaves the decision to the LLM.
        """
        query_lower = user_query.lower()

        if self._has_rag_tool() and any(k in query_lower for k in LOCAL_DOCUMENT_KEYWORDS):
            logger.info("Selected tool (keyword match): rag_search")
            return True, "rag_search"

        if self.is_explicit_web_search_intent(query_lower):
            logger.info("Selected tool (explicit web intent): web_search")
            return True, "web_search"

        if any(keyword in query_lower for keyword in _WIKI_KEYWORDS):
            logger.info("Selected tool (keyword match): wiki_lookup")
            return True, "wiki_lookup"

        if _ARITHMETIC_ONLY.match(user_query):
            logger.info("No tools needed (arithmetic)")
            return True, None

        if _CURRENT_INFO.search(query_lower):
            logger.info("Selected tool (current-information wording): web_search")
            return True, "web_search"

        return False, None

    @staticmethod
    def _build_tool_decision_prompt(decision_query: str, options: list[str], plugin_tools: list) -> str:
        """One-word tool-choice prompt listing exactly the tools in *options*."""
        return f"""Question: "{decision_query}"

Which tool does answering this question need?
- none: timeless general knowledge, math, definitions you know reliably, small talk
- web_search: current or recent information, news, prices, versions, niche facts
- wiki_lookup: encyclopedic background on a person, place, event or concept""" + (
            "\n- rag_search: the user's own locally stored documents" if "rag_search" in options else ""
        ) + "".join(f"\n- {tool.name}: {tool.description}" for tool in plugin_tools) + f"""

Respond with exactly one word: {", ".join(options)}"""

    def _find_tool(self, name: str):
        """The agent's built-in tool called *name*, or None."""
        return next((t for t in self.agent.tools if t.name == name), None)

    def _plugin_tools(self) -> list:
        """Tools of the currently loaded, enabled plugins (never raises)."""
        return active_plugin_tools()

    def _has_rag_tool(self) -> bool:
        return any(getattr(t, "name", "") == "rag_search" for t in (self.agent.tools or []))

    def is_explicit_web_search_intent(self, query: str) -> bool:
        """Detect explicit intent to search the web/internet."""
        query_lower = query.lower()

        if any(keyword in query_lower for keyword in _WEB_SEARCH_PHRASES):
            return True

        return any(tok in query_lower for tok in _SEARCH_INTENT_TOKENS) and any(
            tok in query_lower for tok in _WEB_CONTEXT_TOKENS
        )

    def extract_search_query(self, user_query: str) -> str:
        """Extract search query from user input with conversation context."""
        heuristic_query = self._extract_search_query_heuristic(user_query)
        if heuristic_query:
            logger.info("Extracted search query via heuristic")
            return heuristic_query

        context_hint = ""
        if self.agent.session.conversation_history:
            success, names = safe_execute(
                self.agent._extract_names_from_history,
                default=[],
                log_error=False
            )
            if success and names:
                context_hint = (
                    "\nCONTEXT: The following names/persons were mentioned in the previous "
                    f"conversation: {', '.join(names[:3])}"
                )

        extraction_prompt = f"""Extract the ACTUAL SEARCH TERM from this query: \"{user_query}\"
{context_hint}

Examples:
- \"google for Python Tutorial\" → \"Python Tutorial\"
- \"find information about Berlin\" → \"Berlin\"
- \"what is photosynthesis\" → \"photosynthesis\"
- If CONTEXT exists: \"what does he do for work\" + CONTEXT \"Max Müller\" → \"Max Müller occupation\"

Return ONLY the search term, nothing else."""

        success, search_query = safe_execute(
            lambda: self.agent.llm.generate(
                prompt=extraction_prompt,
                system_prompt="You are an expert in search term extraction. Use context when available.",
                purpose="decision",
                max_tokens=48,
            ).strip().strip('"').strip("'"),
            default=user_query,
            log_error=True
        )

        logger.info("Extracted search query (with context: %s)", bool(context_hint))
        normalized = self._normalize_extracted_query(search_query)
        return normalized if normalized else user_query

    def _extract_search_query_heuristic(self, user_query: str) -> str:
        """Extract search phrase for common explicit search intents without LLM."""
        query = (user_query or "").strip()
        if not query:
            return ""

        for pattern in _SEARCH_INTENT_PATTERNS:
            match = pattern.match(query)
            if match:
                return self._normalize_extracted_query(match.group(1))

        return ""

    def _normalize_extracted_query(self, value: str) -> str:
        """Normalize extracted query to prevent malformed or empty search terms."""
        query = (value or "").strip().strip('"').strip("'")
        query = re.sub(r"\s+", " ", query).strip()

        # Trim trailing punctuation noise from conversational requests.
        query = re.sub(r"[\s\.\,\;\:\!\?\u2026]+$", "", query).strip()

        # Reject obvious non-queries from failed extraction.
        lowered = query.lower()
        if any(marker in lowered for marker in _FAILED_EXTRACTION_MARKERS):
            return ""

        return query

    def execute_selected_tool(self, tool_name: str | PluginTool, search_query: str, original_query: str) -> str:
        """Execute the selected tool and return context."""
        if isinstance(tool_name, str):
            # Explicit name-based calls select a tool at execution time.
            tool_name = tool_name.lower().replace(" ", "_").replace("-", "_")
            if tool_name not in BUILTIN_TOOL_NAMES:
                plugin = next((t for t in self._plugin_tools() if t.name == tool_name), None)
                if plugin is None:
                    return ""
                tool_name = plugin
        if isinstance(tool_name, PluginTool):
            with telemetry.tool_span(tool_name.name, search_query):
                return tool_name.run(search_query)
        if tool_name == "web_search":
            return self.execute_web_search(search_query, original_query)
        if tool_name == "wiki_lookup":
            return self.execute_wiki_search(search_query, original_query)
        if tool_name == "rag_search":
            return self.execute_rag_search(search_query)
        return ""

    def execute_web_search(self, search_query: str, original_query: str) -> str:
        """Execute web search and return formatted context."""
        from tools.web_search import search_with_fallback
        search_config = self.agent.config.get("search", {})
        max_results = search_config.get("max_results", 10)
        region = search_config.get("region", "de-de")
        safesearch = search_config.get("safesearch", "moderate")
        ranking_profile = search_config.get("ranking_profile", "balanced")
        session_max_results = search_config.get("session_max_results", 8)
        context_max_results = search_config.get("context_max_results", 6)
        max_snippet_chars = search_config.get("max_snippet_chars", 220)

        with telemetry.tool_span("web_search", search_query):
            success, results = safe_execute(
                search_with_fallback,
                search_query,
                max_results=max_results,
                region=region,
                safesearch=safesearch,
                ranking_profile=ranking_profile,
                default=[],
                log_error=True
            )

        if not success or not results:
            self.agent.session.set_search_results([], search_query)
            logger.error("Web search failed")
            return ""

        context_results = self.agent._store_compact_search_results(
            results,
            search_query,
            session_max_results=session_max_results,
            context_max_results=context_max_results,
            max_snippet_chars=max_snippet_chars,
        )

        success, context = safe_execute(
            self.agent._format_search_results_with_links,
            context_results,
            default="",
            log_error=True
        )
        return context if success else ""

    def execute_wiki_search(self, search_query: str, original_query: str) -> str:
        """Execute Wikipedia search and return content."""
        return self._run_builtin_tool("wiki_lookup", search_query, failure_log="Wiki lookup failed")

    def execute_rag_search(self, search_query: str) -> str:
        """Execute RAG search and return context."""
        return self._run_builtin_tool("rag_search", search_query)

    def _run_builtin_tool(self, name: str, search_query: str, failure_log: str | None = None) -> str:
        """Run the agent's built-in tool *name*; "" if it is missing or fails."""
        tool = self._find_tool(name)
        if not tool:
            return ""

        success, context = safe_execute(
            tool.func,
            search_query,
            default="",
            log_error=True
        )

        if not success and failure_log:
            logger.warning(failure_log)

        return context if success else ""

    def generate_final_answer(self, user_query: str, context: str, append_sources: bool = False) -> str:
        """Generate final answer with context.

        ``append_sources`` adds the stored web-search results as a source list;
        set it only when ``context`` was built from those results.
        """
        system_prompt = f"""You are Crawllama, a research assistant. Today is {date.today().isoformat()}.
Answer the question in the language it was asked in, using the provided information.
- If sources disagree about what is latest or current, trust official sources and the most recent dates over older pages and forums.
- If the provided information does not answer the question, say so plainly instead of guessing; never invent facts or sources.

Sources: cite the numbered sources you used. For a source with a URL write the complete URL,
e.g. "• [1] https://example.com - Official website". A source without a URL (such as a local
document) is cited by its number and name only - never make up a URL for it."""

        success, final_prompt = safe_execute(
            self.agent.context_manager.build_prompt,
            system_prompt=system_prompt,
            user_query=user_query,
            context=context,
            max_context_tokens=self.agent.context_limit_small,
            default=user_query,
            log_error=True
        )

        if not success:
            logger.error("Failed to build prompt, using simplified version")
            final_prompt = f"{system_prompt}\n\nQuestion: {user_query}"

        success, response = safe_execute(
            self.agent.llm.generate,
            prompt=final_prompt,
            stream=self.agent.config.get("llm", {}).get("stream", False),
            default="Sorry, I could not generate an answer.",
            log_error=True
        )

        if not success or not response:
            logger.error("LLM generation failed completely")
            return "Sorry, an error occurred while generating the answer. Please try again."

        if append_sources and self.agent.session.last_search_results:
            success, urls = safe_execute(
                self.agent._append_source_urls,
                default="",
                log_error=False
            )
            if success and urls:
                response += urls

        return response
