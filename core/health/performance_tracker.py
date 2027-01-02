"""Performance Tracker - Monitor response times and throughput.

This module tracks:
- Response times for LLM queries
- Search operation durations
- Cache hit rates
- Request throughput
"""

import math
import statistics
import threading
import time
from collections import deque
from dataclasses import dataclass
from datetime import datetime, timedelta
from itertools import islice


@dataclass
class PerformanceMetric:
    """Individual performance measurement."""
    operation: str
    duration_ms: float
    timestamp: datetime
    success: bool
    details: dict | None = None


@dataclass
class PerformanceStats:
    """Aggregated performance statistics."""
    operation: str
    count: int
    avg_duration_ms: float
    min_duration_ms: float
    max_duration_ms: float
    p50_duration_ms: float
    p95_duration_ms: float
    p99_duration_ms: float
    success_rate: float
    throughput_per_min: float
    last_updated: datetime


def _nearest_rank(sorted_values: list[float], fraction: float) -> float:
    """Nearest-rank percentile of a non-empty ascending list."""
    # ceil(p*n) - 1: int(p*n) was one rank too high, so the median of
    # [100, 900] was 900 and P95 of 20 samples was the maximum
    return sorted_values[max(0, math.ceil(len(sorted_values) * fraction) - 1)]


class PerformanceTracker:
    """Track and analyze performance metrics."""

    def __init__(self, max_history: int = 1000, window_minutes: int = 60):
        """Initialize performance tracker.
        
        Args:
            max_history: Maximum number of metrics to keep per operation
            window_minutes: Time window for throughput calculation
        """
        self.max_history = max_history
        self.window_minutes = window_minutes
        
        # Store metrics per operation type
        self._metrics: dict[str, deque] = {}
        self._lock = threading.Lock()
        
        # Cache stats to avoid recalculation
        self._cached_stats: dict[str, tuple[float, PerformanceStats]] = {}
        self._cache_ttl = 5.0

    def record(self, operation: str, duration_ms: float, success: bool = True,
               details: dict | None = None):
        """Record a performance metric.
        
        Args:
            operation: Operation type (e.g., 'llm_query', 'web_search')
            duration_ms: Duration in milliseconds
            success: Whether operation succeeded
            details: Optional additional details
        """
        metric = PerformanceMetric(
            operation=operation,
            duration_ms=duration_ms,
            timestamp=datetime.now(),
            success=success,
            details=details
        )
        
        with self._lock:
            if operation not in self._metrics:
                self._metrics[operation] = deque(maxlen=self.max_history)
            
            self._metrics[operation].append(metric)
            
            # Invalidate cache for this operation
            self._cached_stats.pop(operation, None)

    def get_stats(self, operation: str) -> PerformanceStats | None:
        """Get performance statistics for an operation.
        
        Args:
            operation: Operation type to get stats for
            
        Returns:
            PerformanceStats object or None if no data
        """
        with self._lock:
            cached = self._cached_stats.get(operation)
            if cached is not None and time.monotonic() < cached[0]:
                return cached[1]
            history = self._metrics.get(operation)
            if not history:
                return None
            metrics = list(history)

        stats = self._calculate_stats(operation, metrics)

        with self._lock:
            # Each record appends a new object, even when the deque is full.
            # A concurrent clear or append invalidates this snapshot.
            current = self._metrics.get(operation)
            if current and current[-1] is metrics[-1]:
                self._cached_stats[operation] = (time.monotonic() + self._cache_ttl, stats)

        return stats

    def get_all_stats(self) -> dict[str, PerformanceStats]:
        """Get statistics for all operations.
        
        Returns:
            Dictionary mapping operation name to stats
        """
        result = {}
        
        with self._lock:
            operations = list(self._metrics.keys())
        
        for operation in operations:
            stats = self.get_stats(operation)
            if stats:
                result[operation] = stats
        
        return result

    def _calculate_stats(self, operation: str, 
                        metrics: list[PerformanceMetric]) -> PerformanceStats:
        """Calculate statistics from metrics.
        
        Args:
            operation: Operation name
            metrics: List of metrics to analyze
            
        Returns:
            PerformanceStats object
        """
        if not metrics:
            return PerformanceStats(
                operation=operation,
                count=0,
                avg_duration_ms=0.0,
                min_duration_ms=0.0,
                max_duration_ms=0.0,
                p50_duration_ms=0.0,
                p95_duration_ms=0.0,
                p99_duration_ms=0.0,
                success_rate=0.0,
                throughput_per_min=0.0,
                last_updated=datetime.now()
            )
        
        sorted_durations = sorted(m.duration_ms for m in metrics)
        count = len(metrics)
        success_count = sum(m.success for m in metrics)
        now = datetime.now()
        cutoff = now - timedelta(minutes=self.window_minutes)
        recent = [m.timestamp for m in metrics if m.timestamp >= cutoff]
        throughput = 0.0
        if recent and self.window_minutes > 0:
            # Concurrent producers can append samples out of timestamp order.
            span_minutes = (now - min(recent)).total_seconds() / 60.0
            throughput = len(recent) / min(self.window_minutes, max(span_minutes, 1.0))

        return PerformanceStats(
            operation=operation,
            count=count,
            avg_duration_ms=statistics.mean(sorted_durations),
            min_duration_ms=sorted_durations[0],
            max_duration_ms=sorted_durations[-1],
            p50_duration_ms=_nearest_rank(sorted_durations, 0.50),
            p95_duration_ms=_nearest_rank(sorted_durations, 0.95),
            p99_duration_ms=_nearest_rank(sorted_durations, 0.99),
            success_rate=success_count / count * 100,
            throughput_per_min=throughput,
            last_updated=now
        )

    def clear(self, operation: str | None = None):
        """Clear metrics.
        
        Args:
            operation: Specific operation to clear, or None to clear all
        """
        with self._lock:
            if operation:
                if operation in self._metrics:
                    self._metrics[operation].clear()
                self._cached_stats.pop(operation, None)
            else:
                self._metrics.clear()
                self._cached_stats.clear()

    def get_recent_metrics(self, operation: str, limit: int = 10) -> list[PerformanceMetric]:
        """Read at most the requested number of recent measurements, newest first."""
        if limit <= 0:
            return []
        with self._lock:
            history = self._metrics.get(operation)
            return list(islice(reversed(history), limit)) if history else []

    def get_operation_types(self) -> list[str]:
        """Get list of all tracked operation types.
        
        Returns:
            List of operation type names
        """
        with self._lock:
            return list(self._metrics.keys())


class PerformanceTimer:
    """Context manager for timing operations."""

    def __init__(self, tracker: PerformanceTracker, operation: str,
                 details: dict | None = None):
        """Initialize timer.
        
        Args:
            tracker: PerformanceTracker instance
            operation: Operation name
            details: Optional details to record
        """
        self.tracker = tracker
        self.operation = operation
        self.details = details
        self.start_time: float | None = None
        self.success = True

    def __enter__(self):
        """Start timing."""
        self.start_time = time.perf_counter()
        self.success = True
        return self

    def __exit__(self, exc_type, exc_val, exc_tb):
        """Stop timing and record."""
        if self.start_time is None:
            raise RuntimeError("PerformanceTimer left without being entered")
        duration_ms = (time.perf_counter() - self.start_time) * 1000
        
        # Mark as failed if exception occurred
        if exc_type is not None:
            self.success = False
        
        self.tracker.record(
            operation=self.operation,
            duration_ms=duration_ms,
            success=self.success,
            details=self.details
        )
        
        return False  # Don't suppress exceptions

    def mark_failure(self):
        """Mark operation as failed."""
        self.success = False
