"""Component Health Checker - Verify all system components.

This module performs health checks on:
- LLM Client connectivity and configuration
- Cache system functionality
- RAG system and embeddings
- Search tools (web, wiki, etc.)
"""

import asyncio
import threading
import time
from dataclasses import dataclass
from datetime import datetime
from enum import Enum
from functools import wraps
from pathlib import Path
from tempfile import TemporaryDirectory

from core.model_registry import DEFAULT_MODELS
from utils.async_utils import run_async
from utils.config_file import read_config
from utils.units import BYTES_PER_GB

# Free disk space below which the file system is reported unhealthy / degraded
DISK_FREE_UNHEALTHY_GB = 1.0
DISK_FREE_DEGRADED_GB = 5.0

CRITICAL_DIRS = ('data', 'logs', 'tools', 'core')
REQUIRED_LLM_CONFIG_KEYS = ('model', 'base_url')


class HealthStatus(Enum):
    """Health status levels."""
    HEALTHY = "healthy"
    DEGRADED = "degraded"
    UNHEALTHY = "unhealthy"
    UNKNOWN = "unknown"


@dataclass
class ComponentHealth:
    """Health status of a component."""
    name: str
    status: HealthStatus
    message: str
    response_time_ms: float
    last_checked: datetime
    details: dict | None = None


def _result(name: str, status: HealthStatus, message: str, start: float,
            details: dict | None = None) -> ComponentHealth:
    """Build a ComponentHealth timed from *start* (a ``time.perf_counter()`` value) to now."""
    return ComponentHealth(
        name=name,
        status=status,
        message=message,
        response_time_ms=(time.perf_counter() - start) * 1000,
        last_checked=datetime.now(),
        details=details,
    )


@dataclass(frozen=True)
class _Settings:
    """One configuration snapshot per scan, including any read failure."""

    data: dict
    error: str | None = None

    @classmethod
    def read(cls, root: Path) -> "_Settings":
        try:
            return cls(read_config(root / "config.json"))
        except FileNotFoundError:
            return cls({}, "config.json not found")
        except (ValueError, OSError, RecursionError) as exc:
            return cls({}, f"Cannot read configuration ({type(exc).__name__})")

    def llm(self) -> dict:
        settings = self.data.get("llm", self.data)
        if not isinstance(settings, dict):
            raise ValueError("Invalid LLM configuration")
        return settings

    def directory(self, root: Path, key: str, default: str) -> Path:
        return root / self.data.get("paths", {}).get(key, default)


def _probe(name: str):
    """Run a synchronous probe off the event loop and contain component failures."""
    def decorate(check):
        @wraps(check)
        async def run(self, settings: _Settings | None = None) -> ComponentHealth:
            start = time.perf_counter()
            try:
                if settings is None:
                    settings = await asyncio.to_thread(_Settings.read, self.project_root)
                status, message, details = await asyncio.to_thread(check, self, settings)
            except Exception as exc:
                status = HealthStatus.UNHEALTHY
                message = f"{name} check failed ({type(exc).__name__})"
                details = None
            return _result(name, status, message, start, details)

        return run
    return decorate


class ComponentHealthChecker:
    """Collect component snapshots without publishing partial or superseded scans."""

    def __init__(self, project_root: Path):
        self.project_root = project_root
        self.last_results: dict[str, ComponentHealth] = {}
        self._lock = threading.Lock()
        self._generation = 0

    async def check_all_async(self) -> dict[str, ComponentHealth]:
        with self._lock:
            self._generation += 1
            generation = self._generation
        settings = await asyncio.to_thread(_Settings.read, self.project_root)
        checks = (
            self._check_llm_client, self._check_cache_system, self._check_rag_system,
            self._check_search_tools, self._check_file_system, self._check_config,
        )
        results = await asyncio.gather(*(check(settings) for check in checks))
        snapshot = {result.name: result for result in results}
        with self._lock:
            if generation == self._generation:
                self.last_results = snapshot.copy()
        return snapshot

    def check_all(self) -> dict[str, ComponentHealth]:
        """Synchronous wrapper for the dashboard."""
        return run_async(self.check_all_async())

    @_probe("LLM Client")
    def _check_llm_client(self, settings: _Settings):
        if settings.error:
            return HealthStatus.UNHEALTHY, settings.error, None
        from core.cloud_llm_client import create_llm_client_from_config

        client = create_llm_client_from_config(settings.llm())
        try:
            model = getattr(client, "model", None)
            if not model:
                return HealthStatus.DEGRADED, "Model not configured", None
            return HealthStatus.HEALTHY, "LLM client initialized successfully", {"model": model}
        finally:
            # Local clients own a requests session, cloud wrappers an SDK client.
            transport = getattr(client, "session", None) or getattr(client, "client", None)
            close = getattr(transport, "close", None)
            if callable(close):
                close()

    @_probe("Cache System")
    def _check_cache_system(self, settings: _Settings):
        from core.cache import CacheManager

        directory = settings.directory(self.project_root, "cache_dir", "data/cache")
        if not directory.is_dir():
            return HealthStatus.DEGRADED, "Cache directory not found", None
        # Probe the same filesystem without evicting entries or replacing a real key.
        with TemporaryDirectory(dir=directory, prefix=".health-") as probe:
            value = {"test": "data"}
            CacheManager(probe).set("probe", value)
            retrieved = CacheManager(probe).get("probe")
        stats = CacheManager(str(directory)).get_stats()
        details = {"cache_files": stats["total_files"], "cache_size_mb": f"{stats['total_size_mb']:.2f}"}
        if retrieved != value:
            return HealthStatus.DEGRADED, "Cache read/write mismatch", details
        return HealthStatus.HEALTHY, "Cache operating normally", details

    @_probe("RAG System")
    def _check_rag_system(self, settings: _Settings):
        directory = settings.directory(self.project_root, "embeddings_dir", "data/embeddings")
        from tools.rag_legacy import LEGACY_INDEX_NAME
        from tools.vector_index import INDEX_NAME

        if not any((directory / name).is_file() for name in (INDEX_NAME, LEGACY_INDEX_NAME)):
            return HealthStatus.DEGRADED, "Embeddings index not found", None
        from tools.rag import existing_document_count

        count = existing_document_count(directory)
        message = f"RAG operational with {count} documents" if count else "RAG initialized (no documents indexed)"
        return HealthStatus.HEALTHY, message, {"document_count": count}

    @_probe("Search Tools")
    def _check_search_tools(self, settings: _Settings):
        from tools.web_search import web_search
        from tools.wiki_lookup import wiki_lookup

        if not callable(web_search) or not callable(wiki_lookup):
            return HealthStatus.UNHEALTHY, "Search tools unavailable", None
        return HealthStatus.HEALTHY, "All search tools available", {"tools": ["web_search", "wiki_lookup"]}

    @_probe("File System")
    def _check_file_system(self, settings: _Settings):
        import psutil

        missing = [name for name in CRITICAL_DIRS if not (self.project_root / name).is_dir()]
        free = psutil.disk_usage(str(self.project_root)).free / BYTES_PER_GB
        details = {"disk_free_gb": f"{free:.2f}"}
        if free < DISK_FREE_UNHEALTHY_GB:
            return HealthStatus.UNHEALTHY, f"Low disk space: {free:.2f} GB free", details
        if free < DISK_FREE_DEGRADED_GB:
            return HealthStatus.DEGRADED, f"Limited disk space: {free:.2f} GB free", details
        if missing:
            return HealthStatus.DEGRADED, f"Missing directories: {', '.join(missing)}", details
        return HealthStatus.HEALTHY, "All critical directories present", details

    @_probe("Configuration")
    def _check_config(self, settings: _Settings):
        if settings.error:
            return HealthStatus.UNHEALTHY, settings.error, None
        llm = settings.llm()
        provider = llm.get("provider", "ollama").lower()
        details = {"config_keys": len(settings.data)}
        if provider not in DEFAULT_MODELS:
            return HealthStatus.UNHEALTHY, "Unsupported LLM provider", details
        required = REQUIRED_LLM_CONFIG_KEYS if provider == "ollama" else ("model",)
        missing = [key for key in required if not isinstance(llm.get(key), str) or not llm[key].strip()]
        if missing:
            return HealthStatus.DEGRADED, f"Missing config keys: {', '.join(missing)}", details
        return HealthStatus.HEALTHY, "Configuration valid", details
