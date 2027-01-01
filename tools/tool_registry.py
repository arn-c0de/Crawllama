"""Tool registry for LangChain agent integration."""
import logging
from threading import Lock
from typing import TYPE_CHECKING

from core import telemetry
from tools.page_reader import read_page
from tools.rag_search import configured_top_k
from tools.search_options import search_options
from tools.web_search import format_search_results, note_results, search_with_fallback
from tools.wiki_lookup import wiki_lookup
from utils.content_sanitizer import sanitize_crawled_content_for_llm

if TYPE_CHECKING:
    from langchain_core.tools import StructuredTool

    from tools.ollama_embeddings import OllamaEncoder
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
        self._owns_rag_manager = False
        self.config = config if config is not None else {}
        logger.info("Tool registry initialized (RAG: %s)", self.rag_enabled)

    # Keep the existing read accessors in sync with the current configuration.
    @property
    def max_results(self) -> int:
        return search_options(self.config)["max_results"]

    @property
    def search_region(self) -> str:
        return search_options(self.config)["region"]

    @property
    def ranking_profile(self) -> str:
        return search_options(self.config)["ranking_profile"]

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
                    encoder = self._configured_encoder()
                    manager = RAGManager(
                        persist_dir=paths.get("embeddings_dir", "data/embeddings"),
                        **({"embedding_function": encoder} if encoder else {}),
                    )
                    if manager.fallback_mode is True:
                        self.rag_enabled = False
                        return None
                    self._rag_manager = manager
                    self._owns_rag_manager = True
                except Exception as e:
                    # Keep other tools available and don't retry initialization
                    # on every request when the dependency or index is missing.
                    logger.warning("RAG initialization failed (%s)", type(e).__name__)
                    self.rag_enabled = False
            return self._rag_manager

    def _configured_encoder(self) -> "OllamaEncoder | None":
        """The Ollama model named in the config, or None for the built-in one."""
        model = self.config.get("rag", {}).get("ollama_embedding_model")
        if not isinstance(model, str) or not model.strip():
            return None
        from core.model_registry import DEFAULT_OLLAMA_BASE_URL
        from tools.ollama_embeddings import OllamaEncoder

        llm = self.config.get("llm", {})
        # With a cloud provider, base_url is not an Ollama server
        local = llm.get("provider", "ollama") == "ollama"
        base_url = (llm.get("base_url") if local else None) or DEFAULT_OLLAMA_BASE_URL
        return OllamaEncoder(base_url, model.strip())

    @rag_manager.setter
    def rag_manager(self, manager: "RAGManager | None") -> None:
        """Borrow an injected manager. Its caller retains ownership."""
        with self._rag_lock:
            if self._rag_manager is manager:
                return
            previous = self._rag_manager if self._owns_rag_manager else None
            self._rag_manager = manager
            self._owns_rag_manager = False
        if previous is not None:
            previous.close()

    def close(self) -> None:
        """Release an already opened index without triggering lazy initialization."""
        with self._rag_lock:
            self.rag_enabled = False
            manager = self._rag_manager if self._owns_rag_manager else None
            self._rag_manager = None
            self._owns_rag_manager = False
        if manager is not None:
            manager.close()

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
            lambda: format_search_results(note_results(search_with_fallback(query, **search_options(self.config)))),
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
        from tools.documents import note_passages
        from tools.rag import format_rag_results

        return self._run_tool(
            "rag_search", query,
            lambda: format_rag_results(note_passages(manager.search(
                query, top_k=configured_top_k(self.config), raise_on_error=True,
            ))),
            "RAG", "RAG search failed",
        )

    def get_tools(self) -> "list[StructuredTool]":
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

    def _build_base_tools(self) -> "tuple[StructuredTool, ...]":
        # Imported on first use: LangChain dominates the CLI's import time.
        from langchain_core.tools import StructuredTool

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

    def _build_rag_tool(self) -> "StructuredTool":
        from langchain_core.tools import StructuredTool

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
