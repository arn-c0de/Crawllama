"""Tool registration must not eagerly load the vector database."""

import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from types import SimpleNamespace
from unittest.mock import Mock

from tools.tool_registry import ToolRegistry


def test_registration_and_disabled_operations_do_not_import_chroma():
    # A fresh interpreter avoids dependence on other tests importing tools.rag.
    subprocess.run(
        [sys.executable, "-c", """
import sys
from tools.tool_registry import ToolRegistry

enabled = ToolRegistry()
assert "rag_search" in {tool.name for tool in enabled.get_tools()}
disabled = ToolRegistry(rag_enabled=False)
assert "rag_search" not in {tool.name for tool in disabled.get_tools()}
assert disabled.rag_manager is None
assert disabled._rag_search_wrapper("query") == "RAG is not enabled."
assert not disabled.add_documents_to_rag(["content"])
assert disabled.get_rag_stats() == {"enabled": False}
assert "tools.rag" not in sys.modules
assert "chromadb" not in sys.modules
"""],
        check=True, timeout=20,
    )


def test_concurrent_first_access_and_all_operations_share_one_manager(monkeypatch):
    manager = Mock()
    manager.get_stats.return_value = {"document_count": 1}
    manager.search.return_value = ["hit"]
    factory = Mock(return_value=manager)
    module = SimpleNamespace(RAGManager=factory, format_rag_results=lambda rows: rows[0])
    monkeypatch.setitem(sys.modules, "tools.rag", module)
    registry = ToolRegistry(config={"paths": {"embeddings_dir": "local-index"}})
    tools = {tool.name: tool for tool in registry.get_tools()}
    factory.assert_not_called()
    start = Barrier(8, timeout=5)

    def access():
        start.wait()
        return registry.rag_manager

    with ThreadPoolExecutor(max_workers=8) as pool:
        futures = [pool.submit(access) for _ in range(8)]
        assert all(f.result() is manager for f in futures)

    assert registry.add_documents_to_rag(["text"])
    manager.add_documents.assert_called_once_with(["text"], None)
    assert tools["rag_search"].func("query") == "hit"
    manager.search.assert_called_once_with("query", top_k=5, raise_on_error=True)
    assert registry.get_rag_stats() == {"enabled": True, "document_count": 1}
    factory.assert_called_once_with(persist_dir="local-index")


def test_initialization_failure_disables_only_rag_and_is_not_retried(monkeypatch):
    factory = Mock(side_effect=RuntimeError("index unavailable"))
    monkeypatch.setitem(sys.modules, "tools.rag", SimpleNamespace(RAGManager=factory))
    registry = ToolRegistry()
    tools = {tool.name: tool for tool in registry.get_tools()}
    assert tools["rag_search"].func("query") == "RAG is not enabled."
    assert registry.get_rag_stats() == {"enabled": False}
    assert not registry.add_documents_to_rag(["text"])
    assert {tool.name for tool in registry.get_tools()} == {"web_search", "read_page", "wiki_lookup"}
    factory.assert_called_once_with(persist_dir="data/embeddings")


def test_explicit_manager_can_be_injected_before_first_use(monkeypatch):
    monkeypatch.setitem(sys.modules, "tools.rag", None)
    registry = ToolRegistry()
    manager = Mock()
    registry.rag_manager = manager
    assert registry.rag_manager is manager
    assert registry.add_documents_to_rag(["text"])


def test_unavailable_index_cannot_report_successful_write(monkeypatch):
    manager = Mock(fallback_mode=True)
    monkeypatch.setitem(sys.modules, "tools.rag", SimpleNamespace(RAGManager=lambda **kw: manager))
    registry = ToolRegistry()
    assert not registry.add_documents_to_rag(["text"])
    assert registry.get_rag_stats() == {"enabled": False}
    manager.add_documents.assert_not_called()


def test_registry_reports_partial_batch_failure():
    from tools.rag import RAGManager

    manager = RAGManager.__new__(RAGManager)
    manager.fallback_mode = False
    manager.collection = Mock()
    manager.collection.add.side_effect = [None, RuntimeError("index full")]
    manager.batch_size = 1
    registry = ToolRegistry()
    registry.rag_manager = manager
    assert not registry.add_documents_to_rag(["first", "second", "third"])
    assert manager.collection.add.call_count == 2


def test_registry_propagates_single_write_result():
    from tools.rag import RAGManager

    manager = RAGManager.__new__(RAGManager)
    manager.fallback_mode = False
    manager.collection = Mock()
    manager.batch_size = 10
    registry = ToolRegistry()
    registry.rag_manager = manager
    assert not registry.add_documents_to_rag([])
    assert registry.add_documents_to_rag(["stored"])
    manager.collection.add.side_effect = RuntimeError("index full")
    assert not registry.add_documents_to_rag(["rejected"])


def test_close_does_not_open_an_index_or_close_a_borrowed_manager(monkeypatch):
    factory = Mock()
    monkeypatch.setitem(sys.modules, "tools.rag", SimpleNamespace(RAGManager=factory))
    unopened = ToolRegistry()
    unopened.close()
    assert unopened.rag_manager is None
    factory.assert_not_called()

    manager = Mock()
    registry = ToolRegistry()
    registry.rag_manager = manager
    registry.close()
    manager.close.assert_not_called()


def test_replacing_or_retiring_a_registry_releases_only_owned_managers(monkeypatch):
    from core.agent_runtime import release_agents

    manager = Mock(fallback_mode=False)
    factory = Mock(return_value=manager)
    monkeypatch.setitem(sys.modules, "tools.rag", SimpleNamespace(RAGManager=factory))
    registry = ToolRegistry()
    agent = SimpleNamespace(tool_registry=registry)
    assert registry.rag_manager is manager
    release_agents(agent, replacement=(None, agent, None))
    manager.close.assert_not_called()
    release_agents(agent, agent)
    registry.close()
    manager.close.assert_called_once_with()
    assert registry.rag_manager is None
    factory.assert_called_once()

    registry = ToolRegistry()
    assert registry.rag_manager is manager
    borrowed = Mock()
    registry.rag_manager = borrowed
    assert manager.close.call_count == 2
    registry.close()
    borrowed.close.assert_not_called()


def test_collection_setup_failure_releases_client_and_preserves_environment(tmp_path, monkeypatch):
    import os

    from tools import rag

    client = Mock()
    client.get_or_create_collection.side_effect = ValueError("unavailable")
    monkeypatch.setattr(rag.chromadb, "PersistentClient", Mock(return_value=client))
    monkeypatch.setenv("CHROMA_CACHE_DIR", "configured")
    monkeypatch.chdir(tmp_path)
    manager = rag.RAGManager(persist_dir=str(tmp_path / "index"))
    assert manager.fallback_mode
    manager.close()
    client.close.assert_called_once_with()
    assert os.environ["CHROMA_CACHE_DIR"] == "configured"
    assert not (tmp_path / "data" / "models").exists()
