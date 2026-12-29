"""Tool registry for LangChain agent integration."""
import logging
from threading import Lock
from typing import TYPE_CHECKING

from langchain_core.tools import StructuredTool

from core import telemetry
from tools.page_reader import read_page
from tools.rag_search import configured_top_k
from tools.search_ranking import DEFAULT_RANKING_PROFILE, DEFAULT_REGION
from tools.web_search import format_search_results, search_with_fallback
from tools.wiki_lookup import wiki_lookup
from utils.content_sanitizer import sanitize_crawled_content_for_llm

if TYPE_CHECKING:
    from tools.rag import RAGManager

logger = logging.getLogger("crawllama")


class ToolRegistry:
    """Registry for managing agent tools."""

    def __init__(self, rag_enabled: bool = True, config: dict | None = None):
        """
        Initialize tool registry.

        Args:
            rag_enabled: Whether to enable RAG tool
            config: Configuration dictionary
        """
        self.rag_enabled = rag_enabled
        self._tools_lock = Lock()
        self._base_tools: tuple[StructuredTool, ...] | None = None
        self._rag_tool: StructuredTool | None = None
        self._rag_lock = Lock()
        self._rag_manager: RAGManager | None = None
        self.config = config or {}

        # Get search config
        search_config = self.config.get("search", {})
        self.max_results = search_config.get("max_results", 10)
        self.search_region = search_config.get("region", DEFAULT_REGION)
        self.ranking_profile = search_config.get("ranking_profile", DEFAULT_RANKING_PROFILE)

        logger.info(
            "Tool registry initialized (RAG: %s, max_results: %s, region: %s)",
            self.rag_enabled, self.max_results, self.search_region,
        )

    @property
    def rag_manager(self) -> "RAGManager | None":
        """Open the index once on first use, even for simultaneous requests."""
        with self._rag_lock:
            if not self.rag_enabled:
                return None
            if self._rag_manager is None:
                try:
                    from tools.rag import RAGManager

                    paths = self.config.get("paths", {})
                    manager = RAGManager(persist_dir=paths.get("embeddings_dir", "data/embeddings"))
                    if manager.fallback_mode is True:
                        self.rag_enabled = False
                        return None
                    self._rag_manager = manager
                except Exception as e:
                    # Keep other tools available and don't retry initialization
                    # on every request when the dependency or index is missing.
                    logger.warning("RAG initialization failed (%s)", type(e).__name__)
                    self.rag_enabled = False
            return self._rag_manager

    @rag_manager.setter
    def rag_manager(self, manager: "RAGManager | None") -> None:
        with self._rag_lock:
            self._rag_manager = manager

    @staticmethod
    def _run_tool(
        span_name: str,
        span_input: str,
        call,
        error_label: str,
        failure_text: str,
        empty_text: str | None = None,
    ) -> str:
        """Run one tool call inside its telemetry span.

        Keep exception details out of logs and model input. Provider errors can
        include the request URL, search terms or local file paths.
        """
        with telemetry.tool_span(span_name, span_input):
            try:
                result = call()
            except Exception as e:
                logger.error("%s tool error (%s)", error_label, type(e).__name__)
                return f"{failure_text}: {type(e).__name__}"
            if empty_text is not None and not result:
                return empty_text
            return result

    def _web_search_wrapper(self, query: str) -> str:
        """Web search tool wrapper."""
        return self._run_tool(
            "web_search", query,
            lambda: format_search_results(search_with_fallback(
                query,
                max_results=self.max_results,
                region=self.search_region,
                ranking_profile=self.ranking_profile,
            )),
            "Web search", "Search failed",
        )

    def _page_reader_wrapper(self, url: str) -> str:
        """Page reader tool wrapper."""
        return self._run_tool(
            "read_page", url, lambda: read_page(url),
            "Page reader", "Page read failed",
            empty_text="Failed to read page or page is empty.",
        )

    def _wiki_lookup_wrapper(self, query: str) -> str:
        """Wikipedia lookup tool wrapper."""
        return self._run_tool(
            "wiki_lookup", query,
            # Anyone can edit Wikipedia: same injection filter and trust-boundary
            # markers as crawled pages and search snippets.
            lambda: sanitize_crawled_content_for_llm(wiki_lookup(query, lang="de", sentences=5) or ""),
            "Wikipedia", "Wikipedia lookup failed",
            empty_text="No Wikipedia article found.",
        )

    def _rag_search_wrapper(self, query: str) -> str:
        """RAG search tool wrapper."""
        manager = self.rag_manager
        if manager is None:
            return "RAG is not enabled."
        from tools.rag import format_rag_results

        return self._run_tool(
            "rag_search", query,
            lambda: format_rag_results(manager.search(
                query, top_k=configured_top_k(self.config), raise_on_error=True,
            )),
            "RAG", "RAG search failed",
        )

    def get_tools(self) -> list[StructuredTool]:
        """Return a fresh list, sharing tool schemas only within this registry."""
        with self._tools_lock:
            if self._base_tools is None:
                self._base_tools = self._build_base_tools()
            tools = list(self._base_tools)
            # Index initialization can disable RAG after the first call.
            if self.rag_enabled:
                if self._rag_tool is None:
                    self._rag_tool = self._build_rag_tool()
                tools.append(self._rag_tool)
            return tools

    def _build_base_tools(self) -> tuple[StructuredTool, ...]:
        return (
            StructuredTool.from_function(
                name="web_search",
                func=self._web_search_wrapper,
                description=(
                    "Search the web for current information. "
                    "Input should be a search query string. "
                    "Use this when you need up-to-date information or facts not in your knowledge base."
                )
            ),
            StructuredTool.from_function(
                name="read_page",
                func=self._page_reader_wrapper,
                description=(
                    "Read and extract content from a web page. "
                    "Input should be a valid URL starting with http:// or https://. "
                    "Use this after getting search results to read full page content."
                )
            ),
            StructuredTool.from_function(
                name="wiki_lookup",
                func=self._wiki_lookup_wrapper,
                description=(
                    "Look up information on Wikipedia (German). "
                    "Input should be a topic or term to search for. "
                    "Use this for encyclopedic knowledge and factual information."
                )
            )
        )

    def _build_rag_tool(self) -> StructuredTool:
        return StructuredTool.from_function(
            name="rag_search",
            func=self._rag_search_wrapper,
            description=(
                "Search in locally stored documents using semantic similarity. "
                "Input should be a search query. "
                "Use this to find information from previously stored documents."
            )
        )

    def add_documents_to_rag(
        self,
        texts: list[str],
        metadatas: list[dict] | None = None
    ) -> bool:
        """
        Add documents to RAG system.

        Args:
            texts: List of text documents
            metadatas: Optional metadata

        Returns:
            True if successful, False otherwise
        """
        manager = self.rag_manager
        if manager is None:
            logger.warning("RAG is not enabled")
            return False

        try:
            return bool(manager.add_documents(texts, metadatas))
        except Exception as e:
            logger.error("Failed to add documents to RAG (%s)", type(e).__name__)
            return False

    def get_rag_stats(self) -> dict:
        """Get RAG statistics."""
        manager = self.rag_manager
        if manager is None:
            return {"enabled": False}

        return {
            "enabled": True,
            **manager.get_stats()
        }
