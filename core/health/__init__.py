"""Health Dashboard Module for CrawlLama Test Management.

This module provides comprehensive health monitoring:
- Tkinter-based GUI for test management
- Rich terminal-based live monitoring dashboard
- System metrics (CPU, RAM, Disk, Network)
- Component health checks (LLM, Cache, RAG, Tools)
- Performance tracking (Response times, Throughput)
- Alert system (Automatic warnings)
- Easy integration helpers

Usage:
    # GUI Dashboard (for tests)
    from core.health import HealthDashboard
    dashboard = HealthDashboard()
    dashboard.run()

    # Terminal Dashboard (for live monitoring)
    from core.health import RichHealthDashboard
    dashboard = RichHealthDashboard(project_root)
    dashboard.start()

    # Quick integration with decorators
    from core.health import monitored

    @monitored("my_operation")
    def expensive_function():
        pass
"""
from core._exports import lazy_exports

__version__ = '1.2.0'
_EXPORTS = {
    "HealthDashboard": ".dashboard",
    "TestRunner": ".test_runner",
    "TestCollector": ".test_collector",
    "ResultParser": ".result_parser",
    "DarkTheme": ".theme",
    "SystemMonitor": ".system_monitor",
    "SystemMetrics": ".system_monitor",
    "ComponentHealthChecker": ".component_checker",
    "HealthStatus": ".component_checker",
    "ComponentHealth": ".component_checker",
    "PerformanceTracker": ".performance_tracker",
    "PerformanceStats": ".performance_tracker",
    "PerformanceTimer": ".performance_tracker",
    "AlertSystem": ".alert_system",
    "Alert": ".alert_system",
    "AlertLevel": ".alert_system",
    "AlertRule": ".alert_system",
    "RichHealthDashboard": ".rich_dashboard",
    "run_terminal_dashboard": ".rich_dashboard",
    "monitored": ".integration",
    "monitored_async": ".integration",
    "HealthMonitoringContext": ".integration",
    "create_monitored_llm_client": ".integration",
    "create_monitored_web_search": ".integration",
    "create_monitored_rag": ".integration",
    "get_performance_tracker": ".integration",
    "get_alert_system": ".integration",
    "get_system_monitor": ".integration",
    "print_health_summary": ".integration",
    "shutdown_monitoring": ".integration",
}
__all__ = list(_EXPORTS)
__getattr__ = lazy_exports(__name__, _EXPORTS)
