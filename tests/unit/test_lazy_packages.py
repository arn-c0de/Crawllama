"""Small modules can be imported without initializing the rest of the application."""
import subprocess
import sys

import pytest


@pytest.mark.parametrize(("leaf", "excluded"), [
    ("core.agent.result_references", ["tools.tool_registry", "core.llm_client", "core.agent.agent"]),
    ("core.osint.query_parser", ["core.osint.company_intel", "core.osint.sources", "core.osint.phone_intel"]),
    ("core.health.palette", ["core.health.rich_dashboard", "core.health.dashboard", "core.health.test_runner"]),
    ("core.memory.constants", ["core.memory.store", "core.memory.persistence"]),
    ("core.agent.intents", ["core.memory.store", "core.agent.agent"]),
    ("core.osint.company_intel", ["core.osint.domain_intel"]),
])
def test_leaf_import_is_lightweight(leaf, excluded):
    subprocess.run(
        [sys.executable, "-c", f"""
import sys
import {leaf}
unexpected = set({excluded!r}).intersection(sys.modules)
assert not unexpected, unexpected
"""], check=True, timeout=20,
    )


def test_package_aliases_resolve_to_the_original_classes():
    from core import agent, health, memory, osint
    from core.agent.agent import SearchAgent
    from core.health.performance_tracker import PerformanceTracker
    from core.memory.store import MemoryStore
    from core.osint.query_parser import OSINTQueryParser

    assert agent.SearchAgent is SearchAgent
    assert health.PerformanceTracker is PerformanceTracker
    assert memory.MemoryStore is MemoryStore
    assert osint.OSINTQueryParser is OSINTQueryParser
    with pytest.raises(AttributeError):
        getattr(osint, "UnknownAnalyzer")
