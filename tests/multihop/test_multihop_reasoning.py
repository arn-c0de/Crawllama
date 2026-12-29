"""Tests for multi-hop reasoning and advanced agent capabilities."""
import logging
from unittest.mock import Mock, patch

import pytest

logger = logging.getLogger("crawllama")


@pytest.fixture
def mock_config():
    """Mock configuration for testing."""
    return {
        "llm": {
            "base_url": "http://127.0.0.1:11434",
            "model": "qwen2.5:3b",
            "temperature": 0.7
        },
        "rag": {
            "enabled": False
        }
    }


@pytest.fixture
def mock_llm_client():
    """Mock LLM client."""
    mock_client = Mock()
    mock_client.generate = Mock(return_value="Mocked response")
    return mock_client


@pytest.fixture
def mock_tool_registry():
    """Mock tool registry."""
    mock_registry = Mock()

    # Mock web search tool
    mock_tool = Mock()
    mock_tool.name = "web_search"
    mock_tool.func = Mock(return_value="Mocked search results")

    mock_registry.get_tools = Mock(return_value=[mock_tool])
    return mock_registry


class TestMultiHopReasoning:
    """Test multi-hop reasoning capabilities."""

    @patch('core.llm_client.OllamaClient')
    @patch('core.langgraph_agent.ToolRegistry')
    def test_agent_initialization(self, mock_tool_reg, mock_ollama, mock_config):
        """Test multi-hop agent initialization."""
        # Mock the OllamaClient constructor
        mock_ollama_instance = Mock()
        mock_ollama.return_value = mock_ollama_instance
        
        # Mock the ToolRegistry constructor  
        mock_tool_reg_instance = Mock()
        mock_tool_reg.return_value = mock_tool_reg_instance
        
        from core.langgraph_agent import MultiHopReasoningAgent

        agent = MultiHopReasoningAgent(
            config=mock_config,
            max_hops=3,
            confidence_threshold=0.7
        )

        assert agent.max_hops == 3
        assert agent.confidence_threshold == 0.7
        assert agent.graph is not None

    @pytest.fixture
    def make_agent(self, mock_config, mock_llm_client, mock_tool_registry):
        from core.langgraph_agent import MultiHopReasoningAgent

        def build(replies, max_hops=3):
            mock_llm_client.generate.side_effect = replies
            with (
                patch("core.llm_client.OllamaClient", return_value=mock_llm_client),
                patch("core.langgraph_agent.ToolRegistry", return_value=mock_tool_registry),
            ):
                return MultiHopReasoningAgent(config=mock_config, max_hops=max_hops)

        with patch("core.langgraph_agent.consult_plugin_tools", return_value=None):
            yield build

    def test_simple_query(self, make_agent):
        agent = make_agent([
            "COMPLETE: YES\nCONFIDENCE: 90",
            "Final answer to the question",
            "COMPLETE: YES\nQUALITY: 90",
        ])
        result = agent.query("Was ist Python?")
        assert result["answer"] == "Final answer to the question"
        assert result["steps"] == 1
        assert result["search_queries"] == ["Was ist Python?"]
        assert agent.llm.generate.call_count == 3

    def test_complex_multihop_query(self, make_agent, mock_tool_registry):
        agent = make_agent([
            "COMPLETE: NO\nMISSING_INFO: Need more details\nCONFIDENCE: 40",
            "Follow-up query",
            "COMPLETE: YES\nCONFIDENCE: 85",
            "Comprehensive final answer",
            "COMPLETE: YES\nQUALITY: 90",
        ])
        mock_tool_registry.get_tools()[0].func.side_effect = [
            [{"title": "Python", "url": "https://example.com/python", "snippet": "First source"}],
            [{"title": "JavaScript", "url": "https://example.com/js", "snippet": "Second source"}],
        ]
        question = "Compare Python and JavaScript for web development"
        result = agent.query(question)
        assert result["steps"] == 2
        assert result["search_queries"] == [question, "Follow-up query"]
        assert result["answer"] == "Comprehensive final answer"
        prompt = agent.llm.generate.call_args_list[3].args[0]
        assert "First source" in prompt and "Second source" in prompt

    def test_max_hops_limit(self, make_agent):
        agent = make_agent([
            "COMPLETE: NO\nCONFIDENCE: 30",
            "query 1",
            "COMPLETE: NO\nCONFIDENCE: 40",
            "Final answer despite low confidence",
            "COMPLETE: NO\nQUALITY: 30",
        ], max_hops=2)
        result = agent.query("Complex question")
        assert result["answer"] == "Final answer despite low confidence"
        assert result["steps"] == 2
        assert result["search_queries"] == ["Complex question", "query 1"]
        assert agent.llm.generate.call_count == 5

    def test_confidence_improvement(self, make_agent):
        agent = make_agent([
            "COMPLETE: YES\nCONFIDENCE: 60",
            "First answer",
            "COMPLETE: NO\nQUALITY: 50",
            "specific follow-up query",
            "COMPLETE: YES\nCONFIDENCE: 80",
            "Final comprehensive answer",
            "COMPLETE: YES\nQUALITY: 85",
        ])
        result = agent.query("Question requiring research")
        assert result["steps"] == 2
        assert result["answer"] == "Final comprehensive answer"
        assert result["confidence"] == pytest.approx(.85)
        assert agent.llm.generate.call_count == 7


class TestParallelSearch:
    """Test parallel search capabilities."""

    def test_parallel_search_manager(self):
        """Test parallel search manager initialization."""
        from utils.parallel_search import ParallelSearchManager

        manager = ParallelSearchManager(max_workers=4, timeout=30)
        assert manager.max_workers == 4
        assert manager.timeout == 30

    def test_parallel_aspect_search(self):
        """Test parallel search across multiple aspects."""
        from utils.parallel_search import ParallelSearchManager

        manager = ParallelSearchManager(max_workers=3)

        # Mock search function
        def mock_search(query: str) -> str:
            return f"Results for: {query}"

        aspects = ["technical", "historical", "current"]
        result = manager.parallel_search(
            base_query="Python programming",
            aspects=aspects,
            search_func=mock_search
        )

        assert result["total_aspects"] == 3
        assert result["aspects_completed"] >= 0
        assert "combined_result" in result
        assert "elapsed_time" in result

    def test_parallel_map(self):
        """Test parallel map operation."""
        from utils.parallel_search import parallel_map

        def double(x):
            return x * 2

        items = [1, 2, 3, 4, 5]
        results = parallel_map(double, items, max_workers=2)

        assert results == [2, 4, 6, 8, 10]

    def test_entity_comparison(self):
        """Test parallel entity comparison."""
        from utils.parallel_search import compare_entities_parallel

        def mock_search(query: str) -> str:
            return f"Info about {query}"

        entities = ["Python", "JavaScript"]
        aspects = ["performance", "popularity"]

        result = compare_entities_parallel(
            entities=entities,
            search_func=mock_search,
            comparison_aspects=aspects
        )

        assert result["entities"] == entities
        assert result["aspects"] == aspects
        assert "comparisons" in result


class TestLazyLoading:
    """Test lazy loading system."""

    def test_tool_loader_initialization(self):
        """Test tool loader initialization."""
        from core.unified_loader import get_unified_loader

        loader = get_unified_loader()
        assert loader is not None
        assert len(loader._tool_configs) > 0

    def test_lazy_tool_loading(self):
        """Test that tools are loaded on demand."""
        from core.unified_loader import get_unified_loader

        loader = get_unified_loader()

        # Tool should not be loaded initially
        assert not loader.is_tool_loaded("web_search")

    def test_plugin_discovery(self):
        """Test plugin discovery."""
        from core.unified_loader import get_unified_loader

        loader = get_unified_loader()
        plugins = loader.discover_plugins()

        assert isinstance(plugins, list)


class TestRAGOptimizations:
    """Test RAG optimizations."""

    def test_batch_processing(self):
        """Test batch document processing."""
        from tools.rag import RAGManager

        rag = RAGManager(
            persist_dir="data/test_embeddings",
            batch_size=10
        )

        # Create large document set
        docs = [f"Document {i} with content" for i in range(50)]

        try:
            # Should use batch processing
            rag.add_documents(docs, use_batch=True)

            # Verify documents were added
            stats = rag.get_stats()
            assert stats["document_count"] == 50

        finally:
            rag.clear_collection()

    def test_multi_query_search(self):
        """Test multi-query search."""
        from tools.rag import RAGManager

        rag = RAGManager(
            persist_dir="data/test_embeddings",
            max_workers=2
        )

        # Add test documents
        docs = [
            "Python is a programming language",
            "JavaScript is used for web development",
            "Machine learning with Python"
        ]
        rag.add_documents(docs)

        try:
            # Multi-query search
            queries = ["Python", "programming", "development"]
            results = rag.multi_query_search(queries, top_k=5, deduplicate=True)

            assert isinstance(results, list)
            # Should have deduplicated results
            assert len(results) <= 15

        finally:
            rag.clear_collection()

    def test_relevance_filtering(self):
        """Test search with relevance filtering."""
        from tools.rag import RAGManager

        rag = RAGManager(persist_dir="data/test_embeddings")

        docs = ["Highly relevant document", "Less relevant content"]
        rag.add_documents(docs)

        try:
            # Search with minimum relevance
            results = rag.search("relevant", top_k=5, min_relevance=0.5)

            # All results should meet threshold
            for result in results:
                assert result["relevance"] >= 0.5

        finally:
            rag.clear_collection()


class TestResourceMonitoring:
    """Test resource monitoring (migrated to core.health)."""

    def test_system_monitor(self):
        """Test system monitoring with new health system."""
        from core.health import SystemMonitor

        monitor = SystemMonitor(update_interval=1.0)
        monitor.start()

        # Give it time to collect metrics
        import time
        time.sleep(1.5)

        metrics = monitor.get_latest_metrics()
        monitor.stop()

        assert metrics is not None
        assert metrics.memory_used_gb > 0
        assert metrics.memory_percent >= 0
        assert metrics.memory_total_gb > 0

    def test_performance_tracker(self):
        """Test performance tracking with new health system."""
        from core.health import PerformanceTracker

        tracker = PerformanceTracker()

        # Record some timings (note: duration is in milliseconds now)
        tracker.record("test_op", 1500.0, success=True)
        tracker.record("test_op", 2000.0, success=True)

        stats = tracker.get_stats("test_op")

        assert stats.count == 2
        assert stats.avg_duration_ms == 1750.0
        assert stats.min_duration_ms == 1500.0
        assert stats.max_duration_ms == 2000.0
        assert stats.success_rate == 100.0

    def test_monitored_decorator(self):
        """Test monitoring decorator from new health system."""
        from core.health import monitored

        @monitored("test_function")
        def test_function():
            # Allocate some memory
            data = [i for i in range(10000)]
            return len(data)

        result = test_function()
        assert result == 10000


class TestAsyncUtils:
    """Test async utilities."""

    def test_async_fetcher_initialization(self):
        """Test async fetcher initialization."""
        from utils.async_utils import AsyncFetcher

        fetcher = AsyncFetcher(timeout=30, max_concurrent=5)
        assert fetcher.max_concurrent == 5
        assert fetcher.timeout.total == 30

    def test_batch_processor(self):
        """Test async batch processor."""
        from utils.async_utils import AsyncBatchProcessor

        processor = AsyncBatchProcessor(batch_size=5, max_concurrent=2)
        assert processor.batch_size == 5
        assert processor.max_concurrent == 2


if __name__ == "__main__":
    pytest.main([__file__, "-v", "--log-cli-level=INFO"])
