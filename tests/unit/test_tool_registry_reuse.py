"""Registry-local schema reuse with caller-owned lists."""

from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from unittest.mock import patch

from langchain_core.tools import StructuredTool

from tools.tool_registry import ToolRegistry


def test_dynamic_rag_registration_and_list_isolation():
    with patch.object(StructuredTool, "from_function", wraps=StructuredTool.from_function) as factory:
        registry = ToolRegistry(rag_enabled=False)
        factory.assert_not_called()
        tools = registry.get_tools()
        assert [tool.name for tool in tools] == ["web_search", "read_page", "wiki_lookup"]
        tools.clear()
        assert len(registry.get_tools()) == factory.call_count == 3

        registry.rag_enabled = True
        rag_tool = registry.get_tools()[-1]
        assert rag_tool.name == "rag_search"
        registry.rag_enabled = False
        assert len(registry.get_tools()) == 3
        registry.rag_enabled = True
        assert registry.get_tools()[-1] is rag_tool
        assert factory.call_count == 4


def test_simultaneous_access_builds_one_set_per_registry():
    registry = ToolRegistry()
    start = Barrier(8, timeout=5)

    def access():
        start.wait()
        return registry.get_tools()

    with patch.object(StructuredTool, "from_function", wraps=StructuredTool.from_function) as factory:
        with ThreadPoolExecutor(max_workers=8) as pool:
            futures = [pool.submit(access) for _ in range(8)]
            results = [future.result() for future in futures]
        assert factory.call_count == 4

    assert len({id(tools) for tools in results}) == 8
    for group in zip(*results, strict=True):
        assert all(tool is group[0] for tool in group)
    other = ToolRegistry()
    assert all(tool.func.__self__ is other for tool in other.get_tools())
