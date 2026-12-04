"""Breach sources and manager exports."""
from .base import BreachResult, BreachSource, SourceHealth, SourceType
from .dehashed_source import DeHashedBreachSource
from .github_source import GitHubLeakSource
from .hibp_source import HIBPBreachSource
from .intelx_source import IntelXBreachSource
from .leakcheck_source import LeakCheckBreachSource
from .local_db_source import LocalDBBreachSource
from .manager import BreachManager
from .paste_source import PasteBreachSource
from .snusbase_source import SnusbaseBreachSource


def create_default_manager(config=None) -> BreachManager:
    manager = BreachManager(config=config)
    manager.register_source(HIBPBreachSource(config))
    manager.register_source(LeakCheckBreachSource(config))
    manager.register_source(IntelXBreachSource(config))
    manager.register_source(DeHashedBreachSource(config))
    manager.register_source(SnusbaseBreachSource(config))
    manager.register_source(LocalDBBreachSource(config))
    manager.register_source(GitHubLeakSource(config))
    manager.register_source(PasteBreachSource(config))
    return manager


def any_source_answered(manager_results: dict) -> bool:
    """True if at least one queried breach source answered (did not fail).

    A "not found" from zero answering sources is unknown, not clean.
    """
    queried = manager_results.get("sources_queried", [])
    failed = manager_results.get("sources_failed", [])
    return len(failed) < len(queried)


class BreachManagerMixin:
    """Lazily created BreachManager shared by the email intel modules."""

    _breach_manager: BreachManager | None = None

    def _breach_query(self, email: str, manager_results: dict | None = None) -> dict:
        """``manager_results`` if the caller already has them, else query_all()."""
        if manager_results is not None:
            return manager_results
        if self._breach_manager is None:
            # Module attribute lookup at call time, so tests can monkeypatch it
            from core.osint import sources
            self._breach_manager = sources.create_default_manager()
        return self._breach_manager.query_all(email)


__all__ = [
    "any_source_answered",
    "BreachManagerMixin",
    "BreachSource",
    "BreachResult",
    "SourceType",
    "SourceHealth",
    "BreachManager",
    "create_default_manager",
    "HIBPBreachSource",
    "LeakCheckBreachSource",
    "IntelXBreachSource",
    "DeHashedBreachSource",
    "SnusbaseBreachSource",
    "LocalDBBreachSource",
    "GitHubLeakSource",
    "PasteBreachSource"
]
