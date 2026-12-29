"""Alert System - Monitor and notify about system issues.

This module provides:
- Rule-based alerting
- Alert history and management
- Notification callbacks
"""

import logging
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timedelta
from enum import Enum

logger = logging.getLogger(__name__)


class AlertLevel(Enum):
    """Alert severity levels."""
    INFO = "info"
    WARNING = "warning"
    ERROR = "error"
    CRITICAL = "critical"


# Alerts kept in the history (oldest are dropped)
MAX_ALERT_HISTORY = 100

_SEVERITY = {AlertLevel.INFO: 0, AlertLevel.WARNING: 1, AlertLevel.ERROR: 2, AlertLevel.CRITICAL: 3}


@dataclass
class Alert:
    """System alert."""
    id: str
    level: AlertLevel
    component: str
    message: str
    timestamp: datetime
    acknowledged: bool = False
    resolved: bool = False
    details: dict | None = None


class AlertRule:
    """Base class for alert rules."""

    def __init__(self, name: str, level: AlertLevel, cooldown_minutes: int = 5):
        """Initialize alert rule.
        
        Args:
            name: Rule name
            level: Alert level to generate
            cooldown_minutes: Minutes to wait before re-alerting
        """
        self.name = name
        self.level = level
        self.cooldown = timedelta(minutes=cooldown_minutes)
        self.last_alert_time: datetime | None = None
        self._last_fired: float | None = None
        self._cooldown_lock = threading.RLock()

    def check(self, data: dict) -> str | None:
        """Check if alert should be triggered.
        
        Args:
            data: Current system data
            
        Returns:
            Alert message if triggered, None otherwise
        """
        raise NotImplementedError

    def can_alert(self) -> bool:
        """Check if cooldown period has passed."""
        with self._cooldown_lock:
            return self._last_fired is None or time.monotonic() - self._last_fired >= self.cooldown.total_seconds()

    def _fire(self, condition: object, build_message: Callable[[], str]) -> str | None:
        """Reserve the cooldown only after formatting a successful alert."""
        if not condition:
            return None
        with self._cooldown_lock:
            if not self.can_alert():
                return None
            message = build_message()
            self.last_alert_time = datetime.now()
            self._last_fired = time.monotonic()
            return message


class MetricThresholdRule(AlertRule):
    """Alert when a system metric crosses a threshold (shared by CPU/memory/disk)."""

    def __init__(self, name: str, threshold: float, level: AlertLevel, above: bool = True):
        super().__init__(name, level)
        self.threshold = threshold
        self.above = above  # True: alert when value >= threshold; False: when <=

    def metric_value(self, metrics) -> float:
        """Extract the watched value from a SystemMetrics snapshot."""
        raise NotImplementedError

    def format_message(self, value: float) -> str:
        raise NotImplementedError

    def check(self, data: dict) -> str | None:
        """Return an alert message if the threshold is crossed (respecting cooldown)."""
        metrics = data.get('system_metrics')
        if not metrics:
            return None

        value = self.metric_value(metrics)
        crossed = value >= self.threshold if self.above else value <= self.threshold
        return self._fire(crossed, lambda: self.format_message(value))


class CPUAlertRule(MetricThresholdRule):
    """Alert on high CPU usage."""

    def __init__(self, threshold: float = 90.0, level: AlertLevel = AlertLevel.WARNING):
        super().__init__("High CPU Usage", threshold, level)

    def metric_value(self, metrics) -> float:
        return metrics.cpu_percent

    def format_message(self, value: float) -> str:
        return f"CPU usage at {value:.1f}% (threshold: {self.threshold:.1f}%)"


class MemoryAlertRule(MetricThresholdRule):
    """Alert on high memory usage."""

    def __init__(self, threshold: float = 90.0, level: AlertLevel = AlertLevel.WARNING):
        super().__init__("High Memory Usage", threshold, level)

    def metric_value(self, metrics) -> float:
        return metrics.memory_percent

    def format_message(self, value: float) -> str:
        return f"Memory usage at {value:.1f}% (threshold: {self.threshold:.1f}%)"


class DiskSpaceAlertRule(MetricThresholdRule):
    """Alert on low disk space."""

    def __init__(self, threshold_gb: float = 5.0, level: AlertLevel = AlertLevel.WARNING):
        super().__init__("Low Disk Space", threshold_gb, level, above=False)

    @property
    def threshold_gb(self) -> float:
        return self.threshold

    def metric_value(self, metrics) -> float:
        free = getattr(metrics, 'disk_free_gb', None)
        if free is not None:
            return free
        return metrics.disk_total_gb - metrics.disk_used_gb

    def format_message(self, value: float) -> str:
        return f"Low disk space: {value:.2f} GB free (threshold: {self.threshold:.2f} GB)"


class ComponentHealthAlertRule(AlertRule):
    """Alert on unhealthy components."""

    def __init__(self, level: AlertLevel = AlertLevel.ERROR):
        super().__init__("Component Unhealthy", level)

    def check(self, data: dict) -> str | None:
        """Check component health."""
        health = data.get('component_health')
        if not health:
            return None

        from .component_checker import HealthStatus

        unhealthy = [name for name, status in health.items()
                     if status.status == HealthStatus.UNHEALTHY]
        return self._fire(unhealthy, lambda: f"Unhealthy components: {', '.join(unhealthy)}")


class PerformanceAlertRule(AlertRule):
    """Alert on poor performance."""

    def __init__(self, threshold_ms: float = 5000.0, 
                 level: AlertLevel = AlertLevel.WARNING):
        super().__init__("Slow Performance", level)
        self.threshold_ms = threshold_ms

    def check(self, data: dict) -> str | None:
        """Check performance metrics."""
        stats = data.get('performance_stats')
        if not stats:
            return None

        slow_operations = [
            f"{op_name} (P95: {op_stats.p95_duration_ms:.0f}ms)"
            for op_name, op_stats in stats.items()
            if op_stats.p95_duration_ms >= self.threshold_ms
        ]
        return self._fire(slow_operations,
                          lambda: f"Slow operations detected: {', '.join(slow_operations)}")


class AlertSystem:
    """Manage alerts and notifications."""

    def __init__(self):
        """Initialize alert system."""
        self.alerts: list[Alert] = []
        self.rules: list[AlertRule] = []
        self.callbacks: list[Callable[[Alert], None]] = []
        self._lock = threading.Lock()
        self._alert_counter = 0
        
        # Register default rules
        self._register_default_rules()

    def _register_default_rules(self):
        """Register default alert rules."""
        self.rules = [
            CPUAlertRule(threshold=85.0, level=AlertLevel.WARNING),
            CPUAlertRule(threshold=95.0, level=AlertLevel.ERROR),
            MemoryAlertRule(threshold=85.0, level=AlertLevel.WARNING),
            MemoryAlertRule(threshold=95.0, level=AlertLevel.ERROR),
            DiskSpaceAlertRule(threshold_gb=5.0, level=AlertLevel.WARNING),
            DiskSpaceAlertRule(threshold_gb=1.0, level=AlertLevel.CRITICAL),
            ComponentHealthAlertRule(level=AlertLevel.ERROR),
            PerformanceAlertRule(threshold_ms=5000.0, level=AlertLevel.WARNING),
        ]

    def add_rule(self, rule: AlertRule):
        """Add a custom alert rule.
        
        Args:
            rule: AlertRule instance
        """
        with self._lock:
            self.rules.append(rule)

    def register_callback(self, callback: Callable[[Alert], None]):
        """Register a callback for new alerts.
        
        Args:
            callback: Function to call when alert is created
        """
        with self._lock:
            self.callbacks.append(callback)

    def check_alerts(self, data: dict):
        """Check all rules and create alerts if needed.
        
        Args:
            data: Current system data to check
        """
        # Tiered rules share a name (CPU 85 % WARNING / 95 % ERROR): at 97 %
        # both fired, two alerts for one condition. Keep the most severe.
        triggered: dict[str, tuple[AlertRule, str]] = {}
        with self._lock:
            rules = tuple(self.rules)
        for rule in rules:
            try:
                message = rule.check(data)
                if message:
                    kept = triggered.get(rule.name)
                    if kept is None or _SEVERITY[rule.level] > _SEVERITY[kept[0].level]:
                        triggered[rule.name] = (rule, message)
            except Exception as e:
                logger.warning("Alert rule failed (%s)", type(e).__name__)
        for rule, message in triggered.values():
            self._create_alert(level=rule.level, component=rule.name, message=message)

    def _create_alert(self, level: AlertLevel, component: str, message: str,
                     details: dict | None = None):
        """Create a new alert.
        
        Args:
            level: Alert level
            component: Component name
            message: Alert message
            details: Optional details
        """
        with self._lock:
            self._alert_counter += 1
            alert_id = f"alert_{self._alert_counter}_{int(datetime.now().timestamp())}"
            
            alert = Alert(
                id=alert_id,
                level=level,
                component=component,
                message=message,
                timestamp=datetime.now(),
                details=details
            )
            
            self.alerts.append(alert)
            
            if len(self.alerts) > MAX_ALERT_HISTORY:
                self.alerts = self.alerts[-MAX_ALERT_HISTORY:]
        
            callbacks = tuple(self.callbacks)

        # Callbacks can register listeners and acknowledge alerts.
        for callback in callbacks:
            try:
                callback(alert)
            except Exception as e:
                logger.warning("Alert callback failed (%s)", type(e).__name__)

    def get_alerts(self, unacknowledged_only: bool = False,
                  level: AlertLevel | None = None) -> list[Alert]:
        """Get alerts with optional filtering.
        
        Args:
            unacknowledged_only: Only return unacknowledged alerts
            level: Filter by alert level
            
        Returns:
            List of alerts
        """
        with self._lock:
            alerts = list(self.alerts)
        
        if unacknowledged_only:
            alerts = [a for a in alerts if not a.acknowledged]
        
        if level:
            alerts = [a for a in alerts if a.level == level]
        
        return alerts

    def _find_alert(self, alert_id: str) -> Alert | None:
        """First alert with *alert_id*; the caller holds the lock."""
        return next((alert for alert in self.alerts if alert.id == alert_id), None)

    def acknowledge_alert(self, alert_id: str):
        """Mark alert as acknowledged.
        
        Args:
            alert_id: ID of alert to acknowledge
        """
        with self._lock:
            alert = self._find_alert(alert_id)
            if alert is not None:
                alert.acknowledged = True

    def resolve_alert(self, alert_id: str):
        """Mark alert as resolved.
        
        Args:
            alert_id: ID of alert to resolve
        """
        with self._lock:
            alert = self._find_alert(alert_id)
            if alert is not None:
                alert.resolved = True
                alert.acknowledged = True

    def clear_alerts(self, acknowledged_only: bool = True):
        """Clear alerts.
        
        Args:
            acknowledged_only: Only clear acknowledged alerts
        """
        with self._lock:
            if acknowledged_only:
                self.alerts = [a for a in self.alerts if not a.acknowledged]
            else:
                self.alerts.clear()

    def get_alert_summary(self) -> dict[str, int]:
        """Get summary of alert counts by level.
        
        Returns:
            Dictionary mapping level to count
        """
        with self._lock:
            summary = {level.value: 0 for level in AlertLevel}
            
            for alert in self.alerts:
                if not alert.acknowledged:
                    summary[alert.level.value] += 1
        
        return summary
