# Health Monitoring Dashboard

> **Status:** Current | **Version:** v1.4.12 | **Last Updated:** 2027-01-01 | **Last Reviewed:** 2027-01-01

**Navigation:** [Home](../../README.md) | [Docs](../README.md) | [Starter](DASHBOARD_STARTER.md) | [Test Dashboard](HEALTH_DASHBOARD.md) | [Features](HEALTH_FEATURES.md)

The live monitor shows system load, component state, performance and alerts in the terminal. The same functions are available in Python.

```bash
uv run python scripts/health-dashboard.py --monitor
```

Other ways to start and setup problems: [Quick Start](DASHBOARD_STARTER.md). For tests, see the [Test Dashboard](HEALTH_DASHBOARD.md).

## Live Monitor

| Panel | Content |
|-------|---------|
| System Metrics | CPU, memory, disk space, disk I/O, network; for NVIDIA cards GPU load, temperature and video memory (needs `nvidia-smi`) |
| Component Health | State and response time of the six components, checked every 30 seconds |
| Context Usage | Estimated token use of the saved session |
| Memory Store | Number of entries and file size |
| Performance | Top 5 tracked operations |
| Alerts | Top 5 active alerts |

System usage turns yellow at 60% and red at 80%.

- **Performance is recorded per process.** The separately started monitor does not show operations of a running CLI or API.
- **Context Usage** counts about four characters per token for saved conversation entries and search results, relative to the context window minus the response reserve. The system prompt and next question are not included. The panel follows `paths.session_file` and updates when the session or configuration file changes.

## Component Checks

States are `healthy`, `degraded`, `unhealthy` and `unknown`. Scans run in the background, one at a time, using one configuration snapshot each.

| Component | Check |
|-----------|-------|
| LLM Client | Creates and closes the configured client. Sends no model request, so "healthy" confirms only the local setup |
| Cache System | Writes and reads a test value in a temporary folder inside the cache. Statistics are not affected |
| RAG System | Counts documents. An empty collection is healthy, a missing index degraded, a failed count unhealthy |
| Search Tools | Web and wiki search functions can be called |
| File System | `data`, `logs`, `tools` and `core` exist. Under 5 GB free is degraded, under 1 GB unhealthy |
| Configuration | Provider, model and, if used, the Ollama address |

## Alerts

| Rule | WARNING | ERROR | CRITICAL |
|------|---------|-------|----------|
| CPU | 85% | 95% | |
| Memory | 85% | 95% | |
| Free disk space | 5 GB | | 1 GB |
| Component unhealthy | | Yes | |
| P95 response time | 5 s | | |

Each rule has a cooldown of 5 minutes by default. If several levels of one rule apply, only the most severe alert is raised. The last 100 alerts are kept.

The defaults suit development machines. Suggested values for production: CPU 70/85%, memory 75/90%, response time warning 2 s and error 5 s.

## Python API

### System metrics

```python
import time
from core.health import SystemMonitor

monitor = SystemMonitor(update_interval=1.0)
monitor.start()
try:
    time.sleep(1.5)  # the first values need a moment
    metrics = monitor.get_latest_metrics()
    if metrics is not None:
        print(metrics.cpu_percent, metrics.memory_used_gb, metrics.disk_free_gb)
finally:
    monitor.stop()
```

### Component checks

```python
from pathlib import Path
from core.health import ComponentHealthChecker

checker = ComponentHealthChecker(Path.cwd())
for name, result in checker.check_all().items():  # async: await checker.check_all_async()
    print(name, result.status.value, result.message, result.response_time_ms)
```

### Performance

```python
import time
from core.health import PerformanceTimer, PerformanceTracker

tracker = PerformanceTracker(max_history=1000, window_minutes=60)  # defaults
with PerformanceTimer(tracker, "my_operation") as timer:
    time.sleep(0.1)  # your code; timer.mark_failure() records a failure

stats = tracker.get_stats("my_operation")
print(stats.avg_duration_ms, stats.p95_duration_ms, stats.success_rate)
```

`max_history` applies to each operation. Statistics include minimum, maximum, average, P50, P95, P99, success rate and operations per minute.

### Alerts and custom rules

```python
from core.health import AlertLevel, AlertRule, AlertSystem
from core.health.alert_system import CPUAlertRule

class QueueAlert(AlertRule):
    def __init__(self):
        super().__init__("Queue depth", AlertLevel.WARNING, cooldown_minutes=10)

    def check(self, data: dict) -> str | None:
        depth = data.get("queue_depth", 0)
        return self._fire(depth > 100, lambda: f"{depth} waiting tasks")

alerts = AlertSystem()
# alerts.rules.clear()  # removes the default rules
alerts.add_rule(CPUAlertRule(threshold=70.0, level=AlertLevel.WARNING))
alerts.add_rule(QueueAlert())
alerts.register_callback(lambda alert: print(alert.level.value, alert.component, alert.message))
alerts.check_alerts({"queue_depth": 120})
print(alerts.get_alerts(unacknowledged_only=True))
```

The default rules read `system_metrics` (`monitor.get_latest_metrics()`), `component_health` (`checker.check_all()`) and `performance_stats` (`tracker.get_all_stats()`). Use `acknowledge_alert`, `resolve_alert` and `clear_alerts` to manage alerts.

### Adding monitoring to your code

```python
from core.health import HealthMonitoringContext, monitored, print_health_summary

@monitored("main_task")  # use @monitored_async for async functions
def main():
    pass

with HealthMonitoringContext(interval=30.0) as health:
    main()
    health.check_alerts()  # system and performance rules, not components

print_health_summary()
```

| Helper | Purpose |
|--------|---------|
| `create_monitored_llm_client(config_path)` | Language model client with tracking |
| `create_monitored_web_search()` | Web search with tracking |
| `create_monitored_rag(persist_dir)` | RAG with tracking |
| `get_performance_tracker()`, `get_alert_system()`, `get_system_monitor()` | Shared instances; the system monitor starts on first use |
| `shutdown_monitoring()` | Stops the shared monitor |
| `RichHealthDashboard(project_root, update_interval=2.0).start()` | Live monitor; blocks until Ctrl+C |

## Troubleshooting

| Problem | Solution |
|---------|----------|
| `No module named 'rich'` or `'psutil'` | `uv sync`, then start with `uv run` |
| No metrics | Wait 1-2 seconds after the start |
| Component checks fail | Check `config.json` and create missing folders: `mkdir -p data/cache data/embeddings logs` |
| No performance data | Track operations in the same process with `monitored` or `PerformanceTimer` |

Tests: `uv run pytest tests/other/test_health_monitoring.py -v`
