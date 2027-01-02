"""Integration Helper: Add Health Monitoring to Core Components.

This module provides easy integration of health monitoring
into existing CrawlLama components.
"""

import functools
import time
from collections.abc import Callable

from core.health.performance_tracker import PerformanceTimer
from utils.singleton import lazy_singleton


@lazy_singleton
def get_performance_tracker():
    """Get or create global performance tracker."""
    from core.health import PerformanceTracker
    return PerformanceTracker()


@lazy_singleton
def get_alert_system():
    """Get or create global alert system."""
    from core.health import AlertSystem
    return AlertSystem()


@lazy_singleton
def get_system_monitor():
    """Get or create global system monitor (started on creation)."""
    from core.health import SystemMonitor
    monitor = SystemMonitor(update_interval=1.0)
    monitor.start()
    return monitor


def monitored(operation_name: str | None = None):
    """Decorator to automatically track function performance.
    
    Args:
        operation_name: Custom operation name, defaults to function name
    
    Example:
        @monitored("llm_query")
        def generate_response(prompt):
            return llm.generate(prompt)
    """
    def decorator(func: Callable) -> Callable:
        op_name = operation_name or func.__name__
        
        @functools.wraps(func)
        def wrapper(*args, **kwargs):
            with PerformanceTimer(get_performance_tracker(), op_name):
                return func(*args, **kwargs)
        
        return wrapper
    return decorator


def monitored_async(operation_name: str | None = None):
    """Decorator to automatically track async function performance.
    
    Args:
        operation_name: Custom operation name, defaults to function name
    
    Example:
        @monitored_async("web_search")
        async def search(query):
            return await search_api(query)
    """
    def decorator(func: Callable) -> Callable:
        op_name = operation_name or func.__name__
        
        @functools.wraps(func)
        async def wrapper(*args, **kwargs):
            with PerformanceTimer(get_performance_tracker(), op_name):
                return await func(*args, **kwargs)
        
        return wrapper
    return decorator


class HealthMonitoringContext:
    """Context manager for health monitoring in a section of code.
    
    Example:
        with HealthMonitoringContext() as monitor:
            # Your code here
            result = expensive_operation()
            
            # Optional: manually check alerts
            monitor.check_alerts()
    """
    
    def __init__(self, check_alerts: bool = True, interval: float = 30.0):
        """Initialize monitoring context.
        
        Args:
            check_alerts: Whether to check alerts on exit
            interval: Minimum seconds between alert checks
        """
        self.check_alerts_enabled = check_alerts
        self.check_interval = interval
        self._last_check: float | None = None
        self.tracker = get_performance_tracker()
        self.alerts = get_alert_system()
        self.monitor = get_system_monitor()
    
    def __enter__(self):
        """Enter context."""
        return self
    
    def __exit__(self, exc_type, exc_val, exc_tb):
        """Exit context and optionally check alerts."""
        if self.check_alerts_enabled:
            self.check_alerts()
        return False
    
    def check_alerts(self, force: bool = False):
        """Check alerts if interval has passed.
        
        Args:
            force: Force check even if interval hasn't passed
        """
        current_time = time.monotonic()
        
        if force or self._last_check is None or current_time - self._last_check >= self.check_interval:
            
            # Get current metrics
            metrics = self.monitor.get_latest_metrics()
            stats = self.tracker.get_all_stats()
            
            # Check alerts
            self.alerts.check_alerts({
                'system_metrics': metrics,
                'performance_stats': stats
            })
            
            self._last_check = current_time
    
    def get_stats(self, operation: str | None = None):
        """Get performance stats.
        
        Args:
            operation: Specific operation name, or None for all
        """
        if operation:
            return self.tracker.get_stats(operation)
        return self.tracker.get_all_stats()
    
    def get_metrics(self):
        """Get latest system metrics."""
        return self.monitor.get_latest_metrics()


def create_monitored_llm_client(config_path: str):
    """Create LLM client with automatic performance monitoring.
    
    Args:
        config_path: Path to config.json
    
    Returns:
        Monitored LLM client
    """
    from core.cloud_llm_client import create_llm_client_from_config
    from utils.config_file import read_config

    config = read_config(config_path)
    original_client = create_llm_client_from_config(config.get("llm", {}))
    
    # Wrap generate method
    original_generate = original_client.generate
    
    @monitored("llm_query")
    def monitored_generate(*args, **kwargs):
        return original_generate(*args, **kwargs)
    
    # mypy rejects any assignment to a method. The instance attribute shadows the class
    # method for this client only; a subclass would change the client's type instead.
    original_client.generate = monitored_generate  # type: ignore[method-assign]
    
    return original_client


def create_monitored_web_search():
    """Create web search function with automatic monitoring.
    
    Returns:
        Monitored web search function
    """
    from tools.web_search import web_search as original_search
    
    @monitored("web_search")
    def monitored_search(*args, **kwargs):
        return original_search(*args, **kwargs)
    
    return monitored_search


def create_monitored_rag(persist_dir: str):
    """Create RAG instance with automatic monitoring.
    
    Args:
        persist_dir: Path to embeddings directory
    
    Returns:
        Monitored RAG instance
    """
    from tools.rag import RAGManager

    rag = RAGManager(persist_dir=persist_dir)

    # Wrap search method
    original_search = rag.search

    @monitored("rag_query")
    def monitored_search(*args, **kwargs):
        return original_search(*args, **kwargs)

    rag.search = monitored_search  # type: ignore[method-assign]  # as above: this instance only

    return rag


def print_health_summary(console=None):
    """Print a quick health summary to console.
    
    Args:
        console: Rich Console instance, or None to create one
    """
    from rich import box
    from rich.console import Console
    from rich.table import Table
    
    if console is None:
        console = Console()
    
    tracker = get_performance_tracker()
    monitor = get_system_monitor()
    alerts = get_alert_system()
    
    # System metrics
    metrics = monitor.get_latest_metrics()
    if metrics:
        console.print("\n[bold cyan]📊 System Metrics[/bold cyan]")
        console.print(f"  CPU: {metrics.cpu_percent:.1f}%")
        console.print(f"  Memory: {metrics.memory_percent:.1f}%")
        console.print(f"  Disk: {metrics.disk_percent:.1f}%")
    
    # Performance stats
    stats = tracker.get_all_stats()
    if stats:
        console.print("\n[bold cyan]📈 Performance[/bold cyan]")
        
        table = Table(show_header=True, box=box.SIMPLE)
        table.add_column("Operation", style="cyan")
        table.add_column("Avg", justify="right")
        table.add_column("P95", justify="right")
        table.add_column("Count", justify="right")
        
        for op_name, op_stats in list(stats.items())[:5]:
            table.add_row(
                op_name,
                f"{op_stats.avg_duration_ms:.0f}ms",
                f"{op_stats.p95_duration_ms:.0f}ms",
                str(op_stats.count)
            )
        
        console.print(table)
    
    # Alerts
    active_alerts = alerts.get_alerts(unacknowledged_only=True)
    if active_alerts:
        console.print(f"\n[bold red]🚨 Active Alerts: {len(active_alerts)}[/bold red]")
        for alert in active_alerts[:3]:
            console.print(f"  [{alert.level.value}] {alert.message}")
    else:
        console.print("\n[green]✓ No active alerts[/green]")


def shutdown_monitoring():
    """Shutdown all monitoring components gracefully."""
    monitor = get_system_monitor.take()
    if monitor is not None:
        monitor.stop()


# Convenience exports
__all__ = [
    'HealthMonitoringContext',
    'create_monitored_llm_client',
    'create_monitored_rag',
    'create_monitored_web_search',
    'get_alert_system',
    'get_performance_tracker',
    'get_system_monitor',
    'monitored',
    'monitored_async',
    'print_health_summary',
    'shutdown_monitoring'
]
