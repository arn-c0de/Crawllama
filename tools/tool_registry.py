"""Tool registry for LangChain agent integration."""
import logging

from langchain_core.tools import StructuredTool

from core import telemetry
from tools.page_reader import read_page, sanitize_crawled_content_for_llm
from tools.rag import RAGManager, format_rag_results
from tools.web_search import format_search_results, search_with_fallback
from tools.wiki_lookup import wiki_lookup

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
        self.rag_manager = None
        self.config = config or {}

        # Get search config
        search_config = self.config.get("search", {})
        self.max_results = search_config.get("max_results", 10)
        self.search_region = search_config.get("region", "de-de")
        self.ranking_profile = search_config.get("ranking_profile", "balanced")

        if rag_enabled:
            try:
                paths_config = self.config.get("paths", {})
                embeddings_dir = paths_config.get("embeddings_dir", "data/embeddings")
                self.rag_manager = RAGManager(persist_dir=embeddings_dir)
            except Exception as e:
                logger.warning(f"RAG initialization failed: {e}")
                self.rag_enabled = False

        logger.info(f"Tool registry initialized (RAG: {self.rag_enabled}, max_results: {self.max_results}, region: {self.search_region})")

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

        An exception is logged as ``"<error_label> tool error"`` and returned to
        the agent as ``"<failure_text>: <error>"``; an empty result becomes
        ``empty_text`` when one is given.
        """
        with telemetry.tool_span(span_name, span_input):
            try:
                result = call()
            except Exception as e:
                logger.error(f"{error_label} tool error: {e}")
                return f"{failure_text}: {e}"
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
        if not self.rag_enabled or not self.rag_manager:
            return "RAG is not enabled."
        return self._run_tool(
            "rag_search", query,
            lambda: format_rag_results(self.rag_manager.search(query, top_k=5)),
            "RAG", "RAG search failed",
        )

    def get_tools(self) -> list[StructuredTool]:
        """
        Get list of available tools for the agent.

        Returns:
            List of LangChain StructuredTool objects
        """
        tools = [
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
        ]

        if self.rag_enabled:
            tools.append(
                StructuredTool.from_function(
                    name="rag_search",
                    func=self._rag_search_wrapper,
                    description=(
                        "Search in locally stored documents using semantic similarity. "
                        "Input should be a search query. "
                        "Use this to find information from previously stored documents."
                    )
                )
            )

        logger.info(f"Registered {len(tools)} tools")
        return tools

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
        if not self.rag_enabled or not self.rag_manager:
            logger.warning("RAG is not enabled")
            return False

        try:
            self.rag_manager.add_documents(texts, metadatas)
            return True
        except Exception as e:
            logger.error(f"Failed to add documents to RAG: {e}")
            return False

    def get_rag_stats(self) -> dict:
        """Get RAG statistics."""
        if not self.rag_enabled or not self.rag_manager:
            return {"enabled": False}

        return {
            "enabled": True,
            **self.rag_manager.get_stats()
        }
