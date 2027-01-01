"""Local document search behavior with no embedding downloads."""
from threading import Event
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from core.agent.response_cache import cache_entry, restore_answer
from core.agent.tools_flow import ToolsFlow
from tools.rag import RAGManager
from tools.rag_search import EMBEDDING_ERROR, INDEX_ERROR, NO_DOCUMENTS, EmbeddingUnavailable, configured_top_k
from tools.tool_registry import ToolRegistry


@pytest.fixture
def manager():
    rag = RAGManager.__new__(RAGManager)
    rag.fallback_mode = False
    rag.max_workers = 3
    rag.collection = Mock()
    return rag


@pytest.mark.parametrize(("value", "expected"), [
    (1, 1), (20, 20), (" 8 ", 8), (0, 5), (21, 5), (True, 5),
    (3.4, 5), ("bad", 5), (None, 5),
])
def test_config_document_limit(value, expected):
    assert configured_top_k({"rag": {"top_k": value}}) == expected


def test_registry_applies_limit_and_handles_missing_metadata(manager):
    manager.collection.query.return_value = {
        "documents": [["local text"]], "metadatas": [[None]],
        "distances": [[0.1]], "ids": [["a"]],
    }
    registry = ToolRegistry(config={"rag": {"top_k": 12}})
    registry.rag_manager = manager
    answer = registry._rag_search_wrapper("my files")
    assert "local text" in answer and "unknown" in answer
    manager.collection.query.assert_called_once_with(query_texts=["my files"], n_results=12)


@pytest.mark.parametrize(("error", "expected"), [
    (ValueError("private index detail"), INDEX_ERROR),
    (EmbeddingUnavailable("private index detail"), EMBEDDING_ERROR),
    (None, NO_DOCUMENTS),
])
def test_index_error_is_distinct_from_no_hits_and_does_not_leak(manager, error, expected, caplog):
    if error:
        manager.collection.query.side_effect = error
    else:
        manager.collection.query.return_value = {key: [[]] for key in ("documents", "metadatas", "ids", "distances")}
    assert manager.search("query") == []
    registry = ToolRegistry()
    registry.rag_manager = manager
    flow = ToolsFlow(SimpleNamespace(tools=registry.get_tools(), _is_prompt_injection_attempt=lambda q: False))
    flow.generate_final_answer = Mock()
    result = flow.query_with_tools("Find my files")
    assert result == expected
    assert "private index detail" not in caplog.text
    session = Mock()
    assert cache_entry(result, session, searched=False) is None
    assert restore_answer(result, session) is None
    session.set_search_results.assert_not_called()
    flow.generate_final_answer.assert_not_called()


def test_duplicate_variants_run_once_even_when_output_repeats(manager):
    hit = {"id": "a", "relevance": 1.0, "text": "docs"}
    manager.search = Mock(return_value=[hit])
    assert manager.multi_query_search(["docs", " docs ", ""], deduplicate=False) == [hit, hit]
    manager.search.assert_called_once_with("docs", 5, None)
    manager.search.reset_mock()
    assert manager.hybrid_search("docs")[0]["hybrid_score"] == 1
    manager.search.assert_called_once_with("docs", 10, None)
    assert "hybrid_score" not in hit


def test_parallel_results_keep_request_order_for_ties_and_best_score(manager):
    ready = Event()

    def lookup(query, limit, filters):
        if query == "first":
            assert ready.wait(2)
            return [{"id": "x", "relevance": .8}, {"id": "shared", "relevance": .2}]
        if query == "broken":
            raise ValueError("failed")
        ready.set()
        return [{"id": "y", "relevance": .8}, {"id": "shared", "relevance": .9}]

    manager.search = lookup
    rows = manager.multi_query_search(["first", "broken", "last"])
    assert [row["id"] for row in rows] == ["shared", "x", "y"]


def test_empty_queries_and_nonpositive_limits_skip_index(manager):
    assert manager.multi_query_search(["  ", ""]) == []
    assert manager.hybrid_search("query", top_k=-1) == []
    assert manager.search("query", top_k=0) == []
    manager.collection.query.assert_not_called()


@pytest.mark.parametrize(("field", "bad"), [
    ("distances", float("nan")), ("distances", float("-inf")), ("distances", True),
    ("metadatas", []), ("documents", None), ("ids", None),
])
def test_bad_index_row_is_an_error_not_an_empty_search(manager, field, bad):
    reply = {"documents": [["text"]], "ids": [["a"]], "metadatas": [[None]], "distances": [[0.1]]}
    reply[field][0][0] = bad
    manager.collection.query.return_value = reply
    with pytest.raises(RuntimeError, match="Local index query failed"):
        manager.search("query", raise_on_error=True)
    assert manager.search("query") == []


def test_parallel_variants_keep_request_context_isolated(manager):
    from contextvars import ContextVar

    scope = ContextVar("scope", default="missing")
    scope.set("request")

    def lookup(query, limit, filters):
        label = scope.get()
        scope.set(query)
        return [{"id": query, "scope": label, "relevance": 1.0}]

    manager.search = lookup
    rows = manager.multi_query_search(["first", "second", "third"])
    assert [row["scope"] for row in rows] == ["request"] * 3
    assert scope.get() == "request"
