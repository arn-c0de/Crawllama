"""Tool-driven query flow for SearchAgent."""
import logging
import re
from collections.abc import Callable
from datetime import date
from typing import Any

from core import telemetry
from core.agent.answers import conversation_args, stream_enabled
from core.agent.constants import (
    INJECTION_REFUSAL_MESSAGE,
    LLM_FAILURE_ANSWER,
    URL_PATTERN,
    has_osint_operators,
    is_result_reference,
    mentions_local_documents,
    source_question,
)
from core.agent.injection_guard import is_prompt_injection_attempt
from core.agent.intents import is_memory_query
from core.agent.multihop_search import question_with_context, question_with_topic
from core.agent.privacy_guard import is_private_person_lookup, privacy_refusal
from core.agent.result_flow import is_connection_analysis
from core.agent.result_formatting import format_search_results_with_links, format_source_urls, store_search_results
from core.agent.search_query import CURRENT_INFO as _CURRENT_INFO
from core.agent.search_query import (
    extract_explicit_search_query,
    is_explicit_web_search_intent,
    normalize_extracted_query,
    prefer_current,
    previous_turn_hint,
)
from core.agent.search_query import with_current_year as _with_current_year
from core.plugins.routing import BUILTIN_TOOL_NAMES, active_plugin_tools
from core.plugins.tools import PluginTool
from core.robustness import safe_execute
from tools.rag_search import EMBEDDING_ERROR, INDEX_ERROR, NO_DOCUMENTS, EmbeddingUnavailable
from tools.search_options import search_options
from tools.wiki_lookup import LOOKUP_FAILED, NO_ARTICLE
from utils.content_sanitizer import EXTERNAL_CONTENT_INSTRUCTION

logger = logging.getLogger("crawllama")

NO_CURRENT_RESULTS = (
    "The search returned no results, so I cannot answer this question about current information. "
    "Please try again later."
)
FROM_MEMORY_NOTICE = "Note: the search returned no results. This answer comes from the model alone and is not verified."

#: only numbers, operators and the usual "was ist / what is" framing
_ARITHMETIC_ONLY = re.compile(
    r"^\s*(?:(?:was|wie\s*viel)\s+(?:ist|sind|ergibt)|what\s+is|calculate|berechne|rechne)?\s*"
    r"[\d\s.,+\-*/x×÷^()%=]+[?.!]?\s*(?:antworte nur mit der zahl\.?)?\s*$",
    re.IGNORECASE,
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


_WIKI_KEYWORDS = ("wikipedia", "wiki", "enzyklopädie")


# Small models refused document questions or turned file names into web addresses
# when they got the prompt for web sources.
_DOCUMENT_ANSWER_PROMPT = f"""The user has stored documents on this computer and asks a question about them.
Below are the passages found in these documents. Answer the question with the facts in these passages, in the language of the question.
- {EXTERNAL_CONTENT_INSTRUCTION}
- If the passages do not contain the answer, say so. Never invent facts.
- After each fact, give the file name of the passage in parentheses, for example (notes.txt). Never write web addresses for these files."""


def _report_tool_selected(name: str) -> None:
    attributes: dict[str, Any] = {"gen_ai.tool.name": name}
    telemetry.emit("tool.selected", **attributes)


class PrivateLookupError(Exception):
    """The search term asks for a private person's address or phone number."""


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
        if is_prompt_injection_attempt(user_query):
            logger.warning("Blocked prompt injection attempt in tool query")
            return INJECTION_REFUSAL_MESSAGE

        # "sources 1, 3: ..." names its pages: words, operators or addresses in
        # the question must not start another lookup.
        if source_question(user_query):
            return self.agent.result_flow.handle_result_reference(user_query)

        # A URL or result number can be part of the local search term. Never
        # hand this request to a URL reader, plugin, or external search.
        if mentions_local_documents(user_query.lower()):
            if not self._decide_and_report_tool(user_query):
                return "Local document search is unavailable. Enable RAG and check the local index."
            return self._query_local_documents(user_query)

        # Extract URLs from query
        urls = self.extract_urls_from_query(user_query)

        # Priority 0: Check for OSINT operators
        if self.check_osint_operators(user_query):
            return self.agent.osint_flow.handle_osint_query(user_query)

        # Priority 0.5: Company OSINT intent without explicit operators
        if self.check_company_osint_intent(user_query):
            return self.agent.osint_flow.handle_company_query(user_query)

        # Priority 0.75: Questions about the memory store are answered from the
        # store itself, exactly as in the direct path; routing them to a tool
        # let the LLM answer "what do you remember" from web results.
        if is_memory_query(user_query):
            return self.agent.intel_flow.memory_store_context()

        # Priority 1: Connection analysis (2+ URLs)
        if is_connection_analysis(user_query) or len(urls) >= 2:
            return self.agent.result_flow.handle_connection_analysis(user_query)

        # Priority 2: Single URL processing
        if len(urls) == 1:
            context = self.handle_single_url_processing(urls[0])
            return self.generate_final_answer(user_query, context)

        # Priority 3: Previous search result reference
        if is_result_reference(user_query):
            return self.agent.result_flow.handle_result_reference(user_query)

        # Priority 4: Regular tool-based query. No tool chosen (small talk,
        # knowledge, arithmetic): answer directly with the normal assistant
        # prompt and conversation context, not with an empty "use the provided
        # information" prompt.
        tool_to_use = self._decide_and_report_tool(user_query)
        if not tool_to_use:
            return self.agent.query_direct(user_query)
        if tool_to_use == "rag_search":
            return self._query_local_documents(user_query)
        previous_results = self.agent.session.last_search_results
        try:
            context = self.execute_tool_based_query(user_query, tool_to_use)
        except PrivateLookupError:
            logger.info("Refused private-person lookup")
            return privacy_refusal(user_query)
        if not context:
            return self._answer_without_results(user_query)
        # Only a web search replaces session.last_search_results; after a wiki
        # or RAG lookup those are a previous query's results and must not be
        # appended as this answer's sources.
        return self.generate_final_answer(
            self._with_previous_turn(user_query, question_with_context), context,
            append_sources=self.agent.session.last_search_results is not previous_results,
        )

    def _with_previous_turn(self, user_query: str, combine: Callable[[str, dict], str]) -> str:
        """Add the previous turn to a question that refers to it ("Und sein Vorgänger?")."""
        args = conversation_args(self.agent, user_query)
        return combine(user_query, args["previous_turn"]) if args else user_query

    def _answer_without_results(self, user_query: str) -> str:
        """An empty "use the provided information" prompt made models invent sources."""
        if _CURRENT_INFO.search(user_query.lower()):
            return NO_CURRENT_RESULTS
        return f"{FROM_MEMORY_NOTICE}\n\n{self.agent.query_direct(user_query)}"

    def _query_local_documents(self, user_query: str) -> str:
        """Only generate an answer when the local index returned evidence."""
        context = self.execute_rag_search(user_query)
        if context == f"RAG search failed: {EmbeddingUnavailable.__name__}":
            return EMBEDDING_ERROR
        if (
            not isinstance(context, str) or not context.strip()
            or context.startswith("RAG search failed:") or context == "RAG is not enabled."
        ):
            return INDEX_ERROR
        if context == NO_DOCUMENTS:
            return context
        return self.generate_final_answer(user_query, context, local_documents=True)

    def _decide_and_report_tool(self, user_query: str) -> str | PluginTool | None:
        """decide_which_tool() plus the "tool.selected" telemetry event."""
        tool = self.decide_which_tool(user_query)
        name = tool.name if isinstance(tool, PluginTool) else tool
        _report_tool_selected(name or "none")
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
            _report_tool_selected("read_page")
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

        if mentions_local_documents(user_query.lower()):
            return self.execute_rag_search(user_query)

        search_query = self.extract_search_query(user_query)
        # "Where does she live?" only names a person after the model filled it in.
        if is_private_person_lookup(search_query):
            raise PrivateLookupError
        if tool_to_use == "web_search":
            search_query = _with_current_year(search_query, user_query)

        context = self.execute_selected_tool(tool_to_use, search_query, user_query)
        if not context and tool_to_use == "wiki_lookup":
            logger.info("No Wikipedia article, searching the web instead")
            _report_tool_selected("web_search")
            context = self.execute_selected_tool(
                "web_search", _with_current_year(search_query, user_query), user_query
            )
        return context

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

        if mentions_local_documents(query_lower):
            if not self._has_rag_tool():
                return True, None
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
        return is_explicit_web_search_intent(query)

    def extract_search_query(self, user_query: str) -> str:
        """Extract search query from user input with conversation context."""
        heuristic_query = extract_explicit_search_query(user_query)
        if heuristic_query:
            logger.info("Extracted search query via heuristic")
            return heuristic_query

        context_hint = previous_turn_hint(self.agent.session.conversation_history)

        extraction_prompt = f"""Write the web search query that finds the answer to this question: \"{user_query}\"
{context_hint}
Rules:
- Keep what is being asked (age, birthplace, price, version, ...), not only the subject.
- If the question refers to the previous turn (he, she, it, er, sie, davon, ...), replace that word with the name it stands for. Never leave such a word in the query.
- If the question has its own subject, ignore the previous turn.

Examples:
- \"google for Python Tutorial\" → Python Tutorial
- \"what is photosynthesis\" → photosynthesis
- Previous answer about Max Müller, \"what does he do for work\" → Max Müller occupation

Return ONLY the search query, nothing else."""

        success, search_query = safe_execute(
            lambda: self.agent.llm.generate(
                prompt=extraction_prompt,
                system_prompt="You are an expert in search term extraction. Use context when available.",
                purpose="decision",
                max_tokens=48,
            ),
            default=user_query,
            log_error=True
        )

        logger.info("Extracted search query (with context: %s)", bool(context_hint))
        if not success or not isinstance(search_query, str):
            search_query = ""
        return normalize_extracted_query(search_query) or self._with_previous_turn(user_query, question_with_topic)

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
        with telemetry.tool_span("web_search", search_query):
            success, results = safe_execute(
                search_with_fallback,
                search_query,
                **search_options(self.agent.config),
                default=[],
                log_error=True
            )

        context_results = store_search_results(
            self.agent.session, prefer_current(results, original_query) if success else [], search_query, search_config,
        )
        if not context_results:
            logger.error("Web search failed")
            return ""

        success, context = safe_execute(
            format_search_results_with_links,
            context_results,
            default="",
            log_error=True
        )
        return context if success else ""

    def execute_wiki_search(self, search_query: str, original_query: str) -> str:
        """Execute Wikipedia search and return the article, "" without one."""
        text = self._run_builtin_tool("wiki_lookup", search_query, failure_log="Wiki lookup failed")
        # A failure notice is no evidence: models answered from it.
        return "" if text == NO_ARTICLE or str(text).startswith(LOOKUP_FAILED) else text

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

    def generate_final_answer(
        self, user_query: str, context: str, append_sources: bool = False, *, local_documents: bool = False,
    ) -> str:
        """Generate final answer with context.

        ``append_sources`` adds the stored web-search results as a source list;
        set it only when ``context`` was built from those results.
        ``local_documents`` says that ``context`` holds passages of the user's own files.
        """
        system_prompt = f"""You are Crawllama, a research assistant. Today is {date.today().isoformat()}.
Answer the question in the language it was asked in, using the provided information.
- {EXTERNAL_CONTENT_INSTRUCTION}
- If sources disagree about what is latest or current, trust official sources and the most recent dates over older pages and forums.
- Read every source and answer with the facts it states, even if its wording differs from the question. If a fact that was asked for is in no source, say that it is missing; never invent facts or sources.
- Work out what follows from the facts, such as an age from a birth date and today's date.

Sources: cite the numbered sources you used. For a source with a URL write the complete URL,
e.g. "• [1] https://example.com - Official website". A source without a URL (such as a local
document) is cited by its number and name only - never make up a URL for it."""
        if local_documents:
            system_prompt = _DOCUMENT_ANSWER_PROMPT

        success, final_prompt = safe_execute(
            self.agent.context_manager.build_prompt,
            system_prompt=system_prompt,
            user_query=user_query,
            context=context,
            max_context_tokens=self.agent.context_limit_small,
            default=user_query,
            log_error=True
        )

        if not success or not final_prompt:
            logger.error("Failed to build the answer prompt with retrieved evidence")
            return LLM_FAILURE_ANSWER

        success, response = safe_execute(
            self.agent.llm.generate,
            prompt=final_prompt,
            stream=stream_enabled(self.agent.config),
            default="Sorry, I could not generate an answer.",
            log_error=True
        )

        if not success or not response:
            logger.error("LLM generation failed completely")
            return LLM_FAILURE_ANSWER

        if append_sources and self.agent.session.last_search_results:
            success, urls = safe_execute(
                format_source_urls, self.agent.session.last_search_results,
                default="",
                log_error=False
            )
            if success and urls:
                response += urls

        return response
