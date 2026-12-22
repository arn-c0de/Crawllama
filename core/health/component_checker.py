"""Component Health Checker - Verify all system components.

This module performs health checks on:
- LLM Client connectivity and configuration
- Cache system functionality
- RAG system and embeddings
- Search tools (web, wiki, etc.)
"""

import asyncio
import json
import time
from dataclasses import dataclass
from datetime import datetime
from enum import Enum
from pathlib import Path

from utils.async_utils import run_async

_BYTES_PER_MB = 1024 ** 2
_BYTES_PER_GB = 1024 ** 3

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
    """Build a ComponentHealth timed from *start* (a ``time.time()`` value) to now."""
    return ComponentHealth(
        name=name,
        status=status,
        message=message,
        response_time_ms=(time.time() - start) * 1000,
        last_checked=datetime.now(),
        details=details,
    )


class ComponentHealthChecker:
    """Check health of all system components."""

    def __init__(self, project_root: Path):
        """Initialize health checker.
        
        Args:
            project_root: Path to project root directory
        """
        self.project_root = project_root
        self.last_results: dict[str, ComponentHealth] = {}

    async def check_all_async(self) -> dict[str, ComponentHealth]:
        """Check all components asynchronously.
        
        Returns:
            Dictionary mapping component name to health status
        """
        checks = [
            self._check_llm_client(),
            self._check_cache_system(),
            self._check_rag_system(),
            self._check_search_tools(),
            self._check_file_system(),
            self._check_config()
        ]
        
        results = await asyncio.gather(*checks, return_exceptions=True)
        
        # Store results
        self.last_results = {}
        for result in results:
            if isinstance(result, ComponentHealth):
                self.last_results[result.name] = result
            elif isinstance(result, Exception):
                # Handle exception
                self.last_results["error"] = ComponentHealth(
                    name="Error",
                    status=HealthStatus.UNHEALTHY,
                    message=str(result),
                    response_time_ms=0.0,
                    last_checked=datetime.now()
                )
        
        return self.last_results

    def check_all(self) -> dict[str, ComponentHealth]:
        """Check all components (synchronous wrapper).
        
        Returns:
            Dictionary mapping component name to health status
        """
        return run_async(self.check_all_async())

    async def _check_llm_client(self) -> ComponentHealth:
        """Check LLM client health."""
        name = "LLM Client"
        start = time.time()

        try:
            from core.cloud_llm_client import create_llm_client_from_config

            config_path = self.project_root / "config.json"
            if not config_path.exists():
                return _result(name, HealthStatus.UNHEALTHY, "Config file not found", start)

            with config_path.open(encoding="utf-8") as stream:
                config = json.load(stream)
            client = create_llm_client_from_config(config.get("llm", config))

            # Check if model is configured
            if not hasattr(client, 'model') or not client.model:
                return _result(name, HealthStatus.DEGRADED, "Model not configured", start)

            return _result(
                name, HealthStatus.HEALTHY, "LLM client initialized successfully", start,
                details={'model': getattr(client, 'model', 'unknown')}
            )

        except Exception as e:
            return _result(
                name, HealthStatus.UNHEALTHY,
                f"LLM client initialization failed ({type(e).__name__})", start
            )

    async def _check_cache_system(self) -> ComponentHealth:
        """Check cache system health."""
        name = "Cache System"
        start = time.time()

        try:
            from core.cache import CacheManager

            cache_dir = self.project_root / "data" / "cache"
            cache_dir.mkdir(parents=True, exist_ok=True)

            # Try to initialize cache
            cache = CacheManager(cache_dir=str(cache_dir), ttl_hours=1)

            # Test basic operations
            test_key = "__health_check__"
            test_value = {"test": "data", "timestamp": time.time()}

            cache.set(test_key, test_value)
            retrieved = cache.get(test_key)

            if retrieved != test_value:
                status = HealthStatus.DEGRADED
                message = "Cache read/write mismatch"
            else:
                status = HealthStatus.HEALTHY
                message = "Cache operating normally"

            # Get cache stats
            cache_files = list(cache_dir.glob("*.json"))
            cache_size_mb = sum(f.stat().st_size for f in cache_files) / _BYTES_PER_MB

            return _result(name, status, message, start, details={
                'cache_files': len(cache_files),
                'cache_size_mb': f"{cache_size_mb:.2f}"
            })

        except Exception as e:
            return _result(name, HealthStatus.UNHEALTHY, f"Error: {e}", start)

    async def _check_rag_system(self) -> ComponentHealth:
        """Check RAG system health."""
        name = "RAG System"
        start = time.time()

        try:
            from tools.rag import RAGManager

            embeddings_dir = self.project_root / "data" / "embeddings"

            if not embeddings_dir.exists():
                return _result(name, HealthStatus.DEGRADED, "Embeddings directory not found", start)

            # Try to initialize RAG
            rag = RAGManager(persist_dir=str(embeddings_dir))

            # Check if collection exists and has documents.
            # RAG is healthy even if no documents are indexed yet.
            try:
                collection = rag.collection
                doc_count = collection.count() if hasattr(collection, 'count') else 0

                if doc_count == 0:
                    message = "RAG initialized (no documents indexed)"
                else:
                    message = f"RAG operational with {doc_count} documents"
            except Exception:
                doc_count = 0
                message = "RAG initialized successfully"

            return _result(name, HealthStatus.HEALTHY, message, start,
                           details={'document_count': doc_count})

        except Exception as e:
            return _result(name, HealthStatus.UNHEALTHY, f"Error: {e}", start)

    async def _check_search_tools(self) -> ComponentHealth:
        """Check search tools health."""
        name = "Search Tools"
        start = time.time()

        try:
            from tools.web_search import web_search
            from tools.wiki_lookup import wiki_lookup

            # Check if tools are importable and callable
            if not callable(web_search):
                raise ValueError("web_search is not callable")
            if not callable(wiki_lookup):
                raise ValueError("wiki_lookup is not callable")

            return _result(name, HealthStatus.HEALTHY, "All search tools available", start,
                           details={'tools': ['web_search', 'wiki_lookup']})

        except Exception as e:
            return _result(name, HealthStatus.UNHEALTHY, f"Error: {e}", start)

    async def _check_file_system(self) -> ComponentHealth:
        """Check file system health."""
        name = "File System"
        start = time.time()

        try:
            missing_dirs = [dir_name for dir_name in CRITICAL_DIRS
                            if not (self.project_root / dir_name).exists()]

            if missing_dirs:
                status = HealthStatus.DEGRADED
                message = f"Missing directories: {', '.join(missing_dirs)}"
            else:
                status = HealthStatus.HEALTHY
                message = "All critical directories present"

            # Check disk space
            import psutil
            disk = psutil.disk_usage(str(self.project_root))
            disk_free_gb = disk.free / _BYTES_PER_GB

            if disk_free_gb < DISK_FREE_UNHEALTHY_GB:
                status = HealthStatus.UNHEALTHY
                message = f"Low disk space: {disk_free_gb:.2f} GB free"
            elif disk_free_gb < DISK_FREE_DEGRADED_GB:
                status = HealthStatus.DEGRADED
                message = f"Limited disk space: {disk_free_gb:.2f} GB free"

            return _result(name, status, message, start,
                           details={'disk_free_gb': f"{disk_free_gb:.2f}"})

        except Exception as e:
            return _result(name, HealthStatus.UNHEALTHY, f"Error: {e}", start)

    async def _check_config(self) -> ComponentHealth:
        """Check configuration health."""
        name = "Configuration"
        start = time.time()

        try:
            config_path = self.project_root / "config.json"

            if not config_path.exists():
                return _result(name, HealthStatus.UNHEALTHY, "config.json not found", start)

            # Try to load config
            with open(config_path, encoding='utf-8') as f:
                config = json.load(f)

            # Required keys live under "llm" (nested structure) or at the root (flat)
            llm_config = config['llm'] if 'llm' in config else config
            missing_keys = [key for key in REQUIRED_LLM_CONFIG_KEYS if key not in llm_config]

            if missing_keys:
                status = HealthStatus.DEGRADED
                message = f"Missing config keys: {', '.join(missing_keys)}"
            else:
                status = HealthStatus.HEALTHY
                message = "Configuration valid"

            return _result(name, status, message, start, details={'config_keys': len(config)})

        except Exception as e:
            return _result(name, HealthStatus.UNHEALTHY, f"Error: {e}", start)
