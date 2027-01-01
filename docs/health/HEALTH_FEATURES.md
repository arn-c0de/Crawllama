# Health Monitoring System - Feature Overview

> **Status:** Current | **Version:** v1.4.12 | **Last Updated:** 2027-01-01 | **Last Reviewed:** 2027-01-01

**Navigation:** [Home](../../README.md) | [Docs](../README.md) | [Health Monitoring](HEALTH_MONITORING.md) | [Test Dashboard](HEALTH_DASHBOARD.md) | [Starter](DASHBOARD_STARTER.md)

## Which Document

| Topic | Document |
|-------|----------|
| Install, start and setup problems | [Quick Start](DASHBOARD_STARTER.md) |
| Live monitor, checks, alerts, Python API | [Health Monitoring](HEALTH_MONITORING.md) |
| Running tests in a window | [Test Dashboard](HEALTH_DASHBOARD.md) |

## Components

All classes can be imported from `core.health`.

| Component | File in `core/health/` | Purpose |
|-----------|------------------------|---------|
| `SystemMonitor` | `system_monitor.py` | CPU, memory, disk, network, NVIDIA GPU and memory store metrics in a background thread |
| `ComponentHealthChecker` | `component_checker.py` | Checks language model client, cache, RAG, search tools, file system and configuration |
| `PerformanceTracker`, `PerformanceTimer` | `performance_tracker.py` | Durations, percentiles, success rate, throughput |
| `AlertSystem` | `alert_system.py` | Rules with four levels, cooldown, history and callbacks |
| `RichHealthDashboard` | `rich_dashboard.py` | Live monitor in the terminal |
| `monitored`, `HealthMonitoringContext` and others | `integration.py` | Add monitoring to existing code |
| `HealthDashboard`, `TestCollector`, `TestRunner` | `dashboard.py`, `test_collector.py`, `test_runner.py` | Test dashboard |

## Interpreting Performance

These are guidelines, not the alert thresholds.

| Response time | Rating |
|---------------|--------|
| Under 100 ms | Excellent |
| 100-500 ms | Good |
| 500-1000 ms | Acceptable |
| 1-2 s | Slow |
| Over 2 s | Very slow; normal for many language model calls |

| Throughput (operations/minute) | Rating |
|--------------------------------|--------|
| Over 60 | High |
| 30-60 | Good |
| 10-30 | Low |
| Under 10 | Very low |

| Success rate | Rating |
|--------------|--------|
| 95-100% | Very good |
| 90-95% | Some errors |
| Under 90% | Problematic |

## Version History

- **v1.4.12:** Shared base class `MetricThresholdRule` for CPU, memory and disk alerts; test errors and timeouts count as failures.
- **v1.2.0 (2025-10-24):** System monitor, component checks, performance tracking, alerts, terminal dashboard, integration helpers.
- **v1.0.0:** Test dashboard.
