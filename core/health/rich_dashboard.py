"""Rich Terminal UI for Health Monitoring.

This module provides a beautiful terminal-based dashboard with:
- Live system metrics
- Component health status
- Performance statistics
- Alert notifications
- Context usage tracking
"""

import logging
import threading
import time
from datetime import datetime
from pathlib import Path

from rich import box
from rich.console import Console
from rich.layout import Layout
from rich.live import Live
from rich.panel import Panel
from rich.table import Table
from rich.text import Text

from core.health.palette import threshold_color
from core.memory.store import DEFAULT_MEMORY_FILE

from .alert_system import AlertLevel
from .component_checker import ComponentHealthChecker, HealthStatus
from .context_usage import ContextUsageReader
from .integration import get_alert_system, get_performance_tracker
from .system_monitor import SystemMetrics, SystemMonitor

# Usage percentages (CPU, memory, disk, GPU, token rows) from which a value is shown yellow / red.
USAGE_WARN_PERCENT = 60
USAGE_CRIT_PERCENT = 80
# Context window usage (panel border)
CONTEXT_WARN_PERCENT = 50
CONTEXT_CRIT_PERCENT = 80
# Memory store size
MEMORY_STORE_WARN_ENTRIES = 100
MEMORY_STORE_CRIT_ENTRIES = 500
MEMORY_STORE_WARN_SIZE_KB = 100
MEMORY_STORE_CRIT_SIZE_KB = 500
# Performance panel: durations below these are shown green, otherwise yellow
PERF_AVG_OK_MS = 1000
PERF_P95_OK_MS = 2000

BAR_WIDTH = 20
MAX_PANEL_ROWS = 5  # performance operations / alerts listed per panel
COMPONENT_CHECK_INTERVAL_SECONDS = 30

# (icon, color) per health status / alert level
_HEALTH_ICONS = {
    HealthStatus.HEALTHY: ("✓", "green"),
    HealthStatus.DEGRADED: ("⚠", "yellow"),
    HealthStatus.UNHEALTHY: ("✗", "red"),
}
_UNKNOWN_HEALTH_ICON = ("?", "dim")
_ALERT_ICONS = {
    AlertLevel.CRITICAL: ("🔴", "red bold"),
    AlertLevel.ERROR: ("🟠", "red"),
    AlertLevel.WARNING: ("🟡", "yellow"),
}
_DEFAULT_ALERT_ICON = ("🔵", "blue")
# Display order of alerts: most severe first
_ALERT_SORT_ORDER = {
    AlertLevel.CRITICAL: 0,
    AlertLevel.ERROR: 1,
    AlertLevel.WARNING: 2,
    AlertLevel.INFO: 3,
}
# (label, SystemMetrics attribute) rows of the memory store panel
_MEMORY_STORE_ROWS = (
    ("📧 Emails", "memory_store_emails"),
    ("📱 Phones", "memory_store_phones"),
    ("🌐 IPs", "memory_store_ips"),
    ("👤 Usernames", "memory_store_usernames"),
    ("🔗 Domains", "memory_store_domains"),
    ("📝 Notes", "memory_store_notes"),
)


def _plain_table(show_header: bool = False) -> Table:
    """Borderless table used inside the dashboard panels."""
    return Table(show_header=show_header, box=None, padding=(0, 1))


class RichHealthDashboard:
    """Rich terminal-based health monitoring dashboard."""

    def __init__(self, project_root: Path, update_interval: float = 2.0):
        """Initialize Rich dashboard.

        Args:
            project_root: Path to project root
            update_interval: Seconds between updates
        """
        self.project_root = project_root
        self.update_interval = update_interval

        # Initialize components
        self.console = Console()
        self.system_monitor = SystemMonitor(update_interval=1.0, memory_file=str(project_root / DEFAULT_MEMORY_FILE))
        self.component_checker = ComponentHealthChecker(project_root)
        self.performance_tracker = get_performance_tracker()
        self.alert_system = get_alert_system()

        # State
        self.is_running = False
        self._update_thread: threading.Thread | None = None
        self._stop = threading.Event()
        self._last_component_check: float | None = None
        self._component_check_interval = COMPONENT_CHECK_INTERVAL_SECONDS

        # Context tracking
        self._context_reader = ContextUsageReader(project_root / "config.json")
        self._context_data: dict | None = None

    def start(self):
        """Start the dashboard."""
        self.console.clear()
        self.console.print("[bold green]🦙 CrawlLama Health Monitoring Dashboard[/bold green]")
        self.console.print(f"Project: {self.project_root}")
        self.console.print("Press Ctrl+C to exit\n")

        # Start system monitor
        self._stop = threading.Event()
        self._last_component_check = None
        self.system_monitor.start()

        # Start dashboard
        self.is_running = True

        try:
            self._load_context_data()
            with Live(self._generate_layout(), refresh_per_second=1,
                     console=self.console, screen=False) as live:
                while self.is_running:
                    self._schedule_component_check()
                    self._load_context_data()
                    live.update(self._generate_layout())
                    self._stop.wait(self.update_interval)
        except KeyboardInterrupt:
            self.console.print("\n[yellow]Dashboard stopped by user[/yellow]")
        finally:
            self.stop()

    def stop(self):
        """Stop the dashboard."""
        self.is_running = False
        self._stop.set()
        self.system_monitor.stop()

    def _schedule_component_check(self) -> None:
        """Keep rendering while a slow probe is running. Never overlap scans."""
        if self._stop.is_set() or (self._update_thread and self._update_thread.is_alive()):
            return
        now = time.monotonic()
        if self._last_component_check is not None and now - self._last_component_check < self._component_check_interval:
            return
        self._last_component_check = now
        self._update_thread = threading.Thread(
            target=self._check_components, args=(self._stop,), name="dashboard-health", daemon=True
        )
        self._update_thread.start()

    def _check_components(self, stop: threading.Event) -> None:
        try:
            health = self.component_checker.check_all()
            if stop.is_set():
                return
            self.alert_system.check_alerts({
                "component_health": health,
                "system_metrics": self.system_monitor.get_latest_metrics(),
                "performance_stats": self.performance_tracker.get_all_stats(),
            })
        except Exception as exc:
            logging.getLogger(__name__).warning("Component scan failed (%s)", type(exc).__name__)

    def _generate_layout(self) -> Layout:
        """Generate the dashboard layout."""
        layout = Layout()

        # Create main sections
        layout.split_column(
            Layout(name="header", size=3),
            Layout(name="body"),
            Layout(name="footer", size=3)
        )

        # Split body into columns
        layout["body"].split_row(
            Layout(name="left", ratio=1),
            Layout(name="right", ratio=1)
        )

        # Split left column
        layout["left"].split_column(
            Layout(name="system", ratio=2),
            Layout(name="components", ratio=2)
        )

        # Split right column
        layout["right"].split_column(
            Layout(name="context", ratio=2),
            Layout(name="memory", ratio=2),
            Layout(name="performance", ratio=1),
            Layout(name="alerts", ratio=1)
        )

        # Fill sections
        layout["header"].update(self._create_header())
        layout["system"].update(self._create_system_panel())
        layout["components"].update(self._create_components_panel())
        layout["context"].update(self._create_context_panel())
        layout["memory"].update(self._create_memory_store_panel())
        layout["performance"].update(self._create_performance_panel())
        layout["alerts"].update(self._create_alerts_panel())
        layout["footer"].update(self._create_footer())

        return layout

    def _create_header(self) -> Panel:
        """Create header panel."""
        text = Text.assemble(
            ("🦙 CrawlLama Health Dashboard", "bold green"),
            " | ",
            (datetime.now().strftime("%Y-%m-%d %H:%M:%S"), "cyan")
        )
        return Panel(text, style="bold", box=box.DOUBLE)

    def _create_system_panel(self) -> Panel:
        """Create system metrics panel."""
        metrics = self.system_monitor.get_latest_metrics()

        if not metrics:
            return Panel("Collecting metrics...", title="📊 System Metrics",
                        border_style="blue")

        table = _plain_table()
        table.add_column("Metric", style="cyan")
        table.add_column("Value", justify="right")
        table.add_column("Bar", width=BAR_WIDTH)

        self._add_core_metric_rows(table, metrics)

        if metrics.gpu_available and metrics.gpu_count > 0:
            for i in range(metrics.gpu_count):
                self._add_gpu_rows(table, metrics, i)

        return Panel(table, title="📊 System Metrics", border_style="blue")

    def _add_core_metric_rows(self, table: Table, metrics: SystemMetrics):
        """Add CPU, memory, disk, network, and disk I/O rows."""
        self._add_usage_row(table, "CPU", f"{metrics.cpu_percent:.1f}%", metrics.cpu_percent)
        self._add_usage_row(
            table, "Memory",
            f"{metrics.memory_used_gb:.1f}/{metrics.memory_total_gb:.1f} GB", metrics.memory_percent
        )
        self._add_usage_row(
            table, "Disk",
            f"{metrics.disk_used_gb:.1f}/{metrics.disk_total_gb:.1f} GB", metrics.disk_percent
        )

        table.add_row(
            "Network ↓↑",
            f"[green]{metrics.network_recv_mb:.2f}/{metrics.network_sent_mb:.2f} MB/s[/green]",
            ""
        )

        table.add_row(
            "Disk I/O",
            f"[blue]R:{metrics.disk_read_mb:.2f} W:{metrics.disk_write_mb:.2f} MB/s[/blue]",
            ""
        )

    def _add_gpu_rows(self, table: Table, metrics: SystemMetrics, i: int):
        """Add utilization and VRAM rows for a single GPU."""
        gpu_util = metrics.gpu_utilization[i] if i < len(metrics.gpu_utilization) else 0.0
        gpu_mem_used = metrics.gpu_memory_used[i] if i < len(metrics.gpu_memory_used) else 0.0
        gpu_mem_total = metrics.gpu_memory_total[i] if i < len(metrics.gpu_memory_total) else 1.0
        gpu_temp = metrics.gpu_temperature[i] if i < len(metrics.gpu_temperature) else 0.0

        gpu_mem_percent = (gpu_mem_used / gpu_mem_total * 100) if gpu_mem_total > 0 else 0.0

        # GPU utilization with temperature in the label
        gpu_label = f"GPU {i}" if metrics.gpu_count > 1 else "GPU"
        self._add_usage_row(table, f"{gpu_label} ({gpu_temp:.0f}°C)", f"{gpu_util:.0f}%", gpu_util)

        # GPU memory
        self._add_usage_row(
            table, "  └─ VRAM", f"{gpu_mem_used:.1f}/{gpu_mem_total:.1f} GB", gpu_mem_percent
        )

    def _create_components_panel(self) -> Panel:
        """Create components health panel."""
        health = self.component_checker.last_results

        if not health:
            return Panel("Checking components...", title="🔍 Component Health",
                        border_style="green")

        table = _plain_table()
        table.add_column("Component", style="cyan")
        table.add_column("Status", justify="center", width=10)
        table.add_column("Response", justify="right")

        for name, status in health.items():
            status_icon, status_color = self._get_health_icon(status.status)

            table.add_row(
                name,
                f"[{status_color}]{status_icon}[/{status_color}]",
                f"[dim]{status.response_time_ms:.0f}ms[/dim]"
            )

        return Panel(table, title="🔍 Component Health", border_style="green")

    def _create_performance_panel(self) -> Panel:
        """Create performance statistics panel."""
        stats = self.performance_tracker.get_all_stats()

        if not stats:
            return Panel("No performance data", title="📈 Performance",
                        border_style="yellow")

        table = _plain_table(show_header=True)
        table.add_column("Operation", style="cyan")
        table.add_column("Avg", justify="right")
        table.add_column("P95", justify="right")
        table.add_column("Count", justify="right")

        for op_name, op_stats in list(stats.items())[:MAX_PANEL_ROWS]:
            avg_color = "green" if op_stats.avg_duration_ms < PERF_AVG_OK_MS else "yellow"
            p95_color = "green" if op_stats.p95_duration_ms < PERF_P95_OK_MS else "yellow"

            table.add_row(
                Text(op_name[:15]),
                f"[{avg_color}]{op_stats.avg_duration_ms:.0f}ms[/{avg_color}]",
                f"[{p95_color}]{op_stats.p95_duration_ms:.0f}ms[/{p95_color}]",
                f"[dim]{op_stats.count}[/dim]"
            )

        return Panel(table, title="📈 Performance", border_style="yellow")

    def _create_alerts_panel(self) -> Panel:
        """Create alerts panel."""
        alerts = self.alert_system.get_alerts(unacknowledged_only=True)

        if not alerts:
            return Panel("[green]No active alerts ✓[/green]",
                        title="🚨 Alerts", border_style="red")

        alerts.sort(key=lambda a: _ALERT_SORT_ORDER[a.level])

        table = _plain_table()
        table.add_column("Level", width=8)
        table.add_column("Message")

        for alert in alerts[:MAX_PANEL_ROWS]:
            level_icon, level_color = self._get_alert_icon(alert.level)

            table.add_row(
                f"[{level_color}]{level_icon}[/{level_color}]",
                Text(alert.message, style=level_color)
            )

        return Panel(table, title=f"🚨 Alerts ({len(alerts)})",
                    border_style="red")

    def _create_footer(self) -> Panel:
        """Create footer panel."""
        alert_summary = self.alert_system.get_alert_summary()

        text = Text.assemble(
            ("Alerts: ", "dim"),
            (f"🔴 {alert_summary['critical']} ", "red" if alert_summary['critical'] > 0 else "dim"),
            (f"🟠 {alert_summary['error']} ", "yellow" if alert_summary['error'] > 0 else "dim"),
            (f"🟡 {alert_summary['warning']} ", "yellow" if alert_summary['warning'] > 0 else "dim"),
            " | ",
            ("Press Ctrl+C to exit", "dim")
        )

        return Panel(text, style="dim")

    def _get_usage_color(self, percent: float) -> str:
        """Get color based on usage percentage."""
        return threshold_color(percent, USAGE_WARN_PERCENT, USAGE_CRIT_PERCENT)

    def _add_usage_row(self, table: Table, label: str, text: str, percent: float) -> None:
        """Add a row whose value and bar are colored by the usage percentage."""
        color = self._get_usage_color(percent)
        table.add_row(label, f"[{color}]{text}[/{color}]", self._create_bar(percent, 100, color))

    def _create_bar(self, value: float, max_value: float, color: str) -> str:
        """Create a text-based progress bar."""
        ratio = value / max_value if max_value > 0 else 0.0
        filled = max(0, min(BAR_WIDTH, int(ratio * BAR_WIDTH)))  # clamp: no overflow / ZeroDivision
        bar = "█" * filled + "░" * (BAR_WIDTH - filled)
        return f"[{color}]{bar}[/{color}]"

    def _get_health_icon(self, status: HealthStatus) -> tuple[str, str]:
        """Get icon and color for health status."""
        return _HEALTH_ICONS.get(status, _UNKNOWN_HEALTH_ICON)

    def _get_alert_icon(self, level: AlertLevel) -> tuple[str, str]:
        """Get icon and color for alert level."""
        return _ALERT_ICONS.get(level, _DEFAULT_ALERT_ICON)

    def _load_context_data(self):
        """Load context usage data from the session file."""
        self._context_data = self._context_reader.read()

    def _add_token_row(self, table: Table, label: str, tokens: int, max_tokens: int,
                       percent: float | None = None, bold: bool = False) -> None:
        """Add a colored token-count row with a usage bar to *table*."""
        if percent is None:
            percent = (tokens / max_tokens * 100) if max_tokens > 0 else 0
        color = self._get_usage_color(percent)
        style = f"bold {color}" if bold else color
        table.add_row(label, f"[{style}]{tokens:,}[/{style}]", self._create_bar(tokens, max_tokens, color))

    def _create_context_panel(self) -> Panel:
        """Create context usage panel."""
        if not self._context_data:
            return Panel("No session data available", title="🧠 Context Usage",
                        border_style="magenta")

        data = self._context_data
        max_tokens = data['max_tokens']

        table = _plain_table()
        table.add_column("Metric", style="cyan")
        table.add_column("Value", justify="right")
        table.add_column("Bar", width=15)

        self._add_token_row(table, "Conversation", data['conversation_tokens'], max_tokens)
        self._add_token_row(table, "Search Results", data['search_tokens'], max_tokens)
        self._add_token_row(table, "[bold]Total Used[/bold]", data['total_tokens'], max_tokens,
                            percent=data['usage_percent'], bold=True)
        table.add_row("[green]Available[/green]", f"[green]{data['available_tokens']:,}[/green]", "")
        table.add_row("[dim]Prompt budget[/dim]", f"[dim]{max_tokens:,}[/dim]", "")

        # Session info
        table.add_row("", "", "")
        table.add_row("[dim]Entries[/dim]", f"[dim]{data['conversation_entries']}[/dim]", "")
        table.add_row("[dim]Results[/dim]", f"[dim]{data['search_results_count']}[/dim]", "")

        usage = data['usage_percent']
        title_color = threshold_color(usage, CONTEXT_WARN_PERCENT, CONTEXT_CRIT_PERCENT)
        title = f"🧠 Context Usage ({usage:.1f}%)"

        return Panel(table, title=title, border_style=title_color)

    def _create_memory_store_panel(self) -> Panel:
        """Create memory store panel."""
        metrics = self.system_monitor.get_latest_metrics()

        if not metrics:
            return Panel("Metrics not available", title="💾 Memory Store",
                        border_style="blue")

        table = _plain_table()
        table.add_column("Type", style="cyan")
        table.add_column("Count", justify="right", style="yellow")

        for label, attr in _MEMORY_STORE_ROWS:
            table.add_row(label, f"{getattr(metrics, attr):,}")

        table.add_row("", "")

        # Total entries
        total_color = threshold_color(
            metrics.memory_store_entries, MEMORY_STORE_WARN_ENTRIES, MEMORY_STORE_CRIT_ENTRIES
        )
        table.add_row(
            "[bold]Total Entries[/bold]",
            f"[bold {total_color}]{metrics.memory_store_entries:,}[/bold {total_color}]"
        )

        # File size
        size_color = threshold_color(
            metrics.memory_store_size_kb, MEMORY_STORE_WARN_SIZE_KB, MEMORY_STORE_CRIT_SIZE_KB
        )
        table.add_row(
            "[dim]File Size[/dim]",
            f"[{size_color}]{metrics.memory_store_size_kb:.1f} KB[/{size_color}]"
        )

        # Status indicator in title
        if metrics.memory_store_entries == 0:
            title = "💾 Memory Store (Empty)"
            border_style = "dim"
        else:
            title = f"💾 Memory Store ({metrics.memory_store_entries} entries)"
            border_style = total_color

        return Panel(table, title=title, border_style=border_style)

def run_terminal_dashboard(project_root: Path | None = None):
    """Run the terminal dashboard.

    Args:
        project_root: Project root path, or None to auto-detect
    """
    if project_root is None:
        project_root = Path.cwd()

    dashboard = RichHealthDashboard(project_root)
    dashboard.start()


if __name__ == "__main__":
    run_terminal_dashboard()
