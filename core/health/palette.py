"""Bright status colors shared by the Tk dashboard and the HTML report.

Kept free of tkinter so the report generator can run headless.
"""

INDICATOR_PASSED = '#10b981'
INDICATOR_FAILED = '#ef4444'
INDICATOR_SKIPPED = '#6b7280'
INDICATOR_INFO = '#3b82f6'


def threshold_color(value: float, warn: float, crit: float) -> str:
    """Traffic-light color name: green below *warn*, yellow below *crit*, else red."""
    if value < warn:
        return "green"
    if value < crit:
        return "yellow"
    return "red"
