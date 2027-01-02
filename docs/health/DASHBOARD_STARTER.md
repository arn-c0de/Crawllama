# Health Dashboard - Quick Start Guide

> **Status:** Current | **Version:** v1.4.12 | **Last Updated:** 2027-01-01 | **Last Reviewed:** 2027-01-01

**Navigation:** [Home](../../README.md) | [Docs](../README.md) | [Health Monitoring](HEALTH_MONITORING.md) | [Test Dashboard](HEALTH_DASHBOARD.md) | [Features](HEALTH_FEATURES.md)

How to start the live monitor and the test dashboard, and how to fix setup problems.

## Setup

Run `./setup.sh` (Windows: `setup.bat`) once to create the `.venv`. The test dashboard also needs the testing extra and Tkinter:

```bash
uv sync --extra testing    # also name your other extras, uv sync removes the rest
```

| System | Install Tkinter |
|--------|-----------------|
| Ubuntu/Debian | `sudo apt-get install python3-tk` |
| Fedora | `sudo dnf install python3-tkinter` |
| Arch | `sudo pacman -S tk` |
| Windows/macOS | Usually included; otherwise reinstall Python with tcl/tk support |

If Tkinter is still missing afterwards, delete `.venv` and run the setup script again.

## Start

| Command | Opens |
|---------|-------|
| `./scripts/health-dashboard.sh` or `scripts\health-dashboard.bat` | Menu: live monitor, test dashboard, exit |
| `uv run python scripts/health-dashboard.py` | The same menu |
| `uv run python scripts/health-dashboard.py --monitor` (`-m`) | [Live monitor](HEALTH_MONITORING.md) in the terminal |
| `uv run python scripts/health-dashboard.py --tests` (`-t`) | [Test dashboard](HEALTH_DASHBOARD.md) window |

The starter scripts check that `uv` is installed and then start the menu. They do not accept the flags. `uv run` also updates the environment after a `git pull`. Press Ctrl+C in the terminal to close either dashboard.

## Troubleshooting

| Problem | Solution |
|---------|----------|
| `uv is not installed` | Run `./setup.sh` or `setup.bat`, or install [uv](https://docs.astral.sh/uv/) |
| Permission denied | `chmod +x scripts/health-dashboard.sh` |
| `tkinter` missing | See [Setup](#setup); check with `uv run python -c "import tkinter"` |
| `pytest` missing | `uv sync --extra testing`; check with `uv run pytest --version` |
| No tests found | See [Test Dashboard](HEALTH_DASHBOARD.md#troubleshooting) |
