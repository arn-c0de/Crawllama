"""Result Parser - Parses and aggregates test results."""

import html
import sys
from copy import deepcopy
from datetime import datetime
from heapq import nlargest
from pathlib import Path
from typing import Any

try:
    from .palette import INDICATOR_FAILED, INDICATOR_PASSED, INDICATOR_SKIPPED
except ImportError:  # executed directly as a script: no parent package
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
    from core.health.palette import INDICATOR_FAILED, INDICATOR_PASSED, INDICATOR_SKIPPED

# Colors used for the status badge in the HTML report.
STATUS_COLORS = {
    'passed': INDICATOR_PASSED,
    'failed': INDICATOR_FAILED,
    'skipped': INDICATOR_SKIPPED,
    'timeout': '#f59e0b',
    'error': '#dc2626'
}

DEFAULT_STATUS_COLOR = INDICATOR_SKIPPED

# File-level statuses where the run itself broke (no per-test verdicts), and
# every status that counts as a failure.
CRASHED_STATUSES = ('error', 'timeout')
FAILED_STATUSES = ('failed', *CRASHED_STATUSES)

# CSS for the HTML report. `{status_color}` and the three outcome colors are
# filled in via str.format, so all literal CSS braces are doubled.
REPORT_CSS_TEMPLATE = """\
        body {{
            font-family: Arial, sans-serif;
            margin: 20px;
            background: #f3f4f6;
        }}
        .header {{
            background: white;
            padding: 20px;
            border-radius: 8px;
            margin-bottom: 20px;
            box-shadow: 0 1px 3px rgba(0,0,0,0.1);
        }}
        .header h1 {{
            margin: 0;
            color: #111827;
        }}
        .summary {{
            display: grid;
            grid-template-columns: repeat(auto-fit, minmax(200px, 1fr));
            gap: 15px;
            margin-bottom: 20px;
        }}
        .card {{
            background: white;
            padding: 15px;
            border-radius: 8px;
            box-shadow: 0 1px 3px rgba(0,0,0,0.1);
        }}
        .card h3 {{
            margin: 0 0 10px 0;
            color: #6b7280;
            font-size: 14px;
            text-transform: uppercase;
        }}
        .card .value {{
            font-size: 32px;
            font-weight: bold;
            color: #111827;
        }}
        .status-badge {{
            display: inline-block;
            padding: 5px 15px;
            border-radius: 20px;
            color: white;
            background: {status_color};
            font-weight: bold;
        }}
        .test-list {{
            background: white;
            padding: 20px;
            border-radius: 8px;
            box-shadow: 0 1px 3px rgba(0,0,0,0.1);
        }}
        .test-item {{
            padding: 10px;
            border-bottom: 1px solid #e5e7eb;
        }}
        .test-item:last-child {{
            border-bottom: none;
        }}
        .passed {{ color: {passed}; }}
        .failed {{ color: {failed}; }}
        .skipped {{ color: {skipped}; }}"""


def _failed_count(result: dict[str, Any]) -> int:
    """Failed tests of a file result; an error/timeout without explicit
    failures counts the whole file (at least 1) as failed."""
    failed = result.get('failed', 0) + result.get('test_errors', 0)
    if result.get('status') in CRASHED_STATUSES and failed == 0:
        total = result.get('total', 1) or 1
        # tests that did pass or were skipped are not failures (partial setup error)
        done = result.get('passed', 0) + result.get('skipped', 0)
        return max(1, total - done)
    return failed


class ResultParser:
    """Parses and aggregates test execution results."""

    def __init__(self):
        """Initialize ResultParser."""
        self.results = []
        self.start_time = None
        self.end_time = None

    def add_result(self, result: dict[str, Any]):
        """
        Add a test result.

        Args:
            result: Test result dictionary
        """
        if self.start_time is None:
            self.start_time = datetime.now()

        self.results.append(result)
        self.end_time = datetime.now()

    def clear(self):
        """Clear all results."""
        self.results = []
        self.start_time = None
        self.end_time = None

    def get_summary(self) -> dict[str, Any]:
        """
        Get summary statistics of all results.

        Returns:
            Dictionary with summary statistics
        """
        if not self.results:
            return {
                'total_files': 0,
                'total_tests': 0,
                'passed': 0,
                'failed': 0,
                'skipped': 0,
                'errors': 0,
                'timeout': 0,
                'duration': 0,
                'pass_rate': 0,  # nosec B105 - a percentage, not a password
                'status': 'idle'
            }

        total_passed = sum(r.get('passed', 0) for r in self.results)
        # Error and timeout files without explicit failed tests count the
        # whole file as failed
        total_failed = sum(_failed_count(r) for r in self.results)
        total_skipped = sum(r.get('skipped', 0) for r in self.results)
        total_tests = sum(r.get('total', 0) for r in self.results)
        total_duration = sum(r.get('duration', 0) for r in self.results)

        errors = sum(1 for r in self.results if r.get('status') == 'error')
        timeout = sum(1 for r in self.results if r.get('status') == 'timeout')

        # Calculate pass rate
        pass_rate = (total_passed / total_tests * 100) if total_tests > 0 else 0

        # Determine overall status
        if total_failed > 0 or errors > 0:
            status = 'failed'
        elif timeout > 0:
            status = 'timeout'
        elif total_passed > 0:
            status = 'passed'
        elif total_skipped > 0:
            status = 'skipped'
        else:
            status = 'idle'

        return {
            'total_files': len(self.results),
            'total_tests': total_tests,
            'passed': total_passed,
            'failed': total_failed,
            'skipped': total_skipped,
            'errors': errors,
            'timeout': timeout,
            'duration': total_duration,
            'pass_rate': pass_rate,
            'status': status
        }

    def get_failed_tests(self) -> list[dict[str, Any]]:
        """
        Get all failed test results.

        Returns:
            List of failed test results
        """
        failed = []
        for result in self.results:
            if result.get("status") not in FAILED_STATUSES and not _failed_count(result):
                continue
            filename = result["test_file"]["filename"]
            failures = [
                detail for detail in result.get("details", [])
                if detail.get("outcome") in FAILED_STATUSES
            ]
            if not failures:
                # A timeout or collection failure can have no test-level verdict.
                failures = [{"name": "(file)", "duration": result.get("duration", 0)}]
            for detail in failures:
                failed.append({
                    "file": filename,
                    "test": detail["name"],
                    "error": detail.get("error_message") or result.get("error") or result.get("status"),
                    "duration": detail.get("duration", 0),
                })
        return failed

    def get_category_summary(self) -> dict[str, dict[str, int]]:
        """
        Get summary by category.

        Returns:
            Dictionary with category summaries
        """
        categories: dict[str, dict[str, int]] = {}

        for result in self.results:
            stats = categories.setdefault(
                result['test_file'].get('category', 'other'),
                {'files': 0, 'tests': 0, 'passed': 0, 'failed': 0, 'skipped': 0},
            )
            stats['files'] += 1
            stats['tests'] += result.get('total', 0)
            stats['passed'] += result.get('passed', 0)
            stats['failed'] += _failed_count(result)
            stats['skipped'] += result.get('skipped', 0)

        return categories

    def get_slowest_tests(self, limit: int = 5) -> list[dict[str, Any]]:
        """
        Get the slowest tests.

        Args:
            limit: Maximum number of results to return

        Returns:
            List of slowest tests
        """
        if limit <= 0:
            return []
        rows = (
            {
                "file": result["test_file"]["filename"],
                "test": detail["name"],
                "duration": detail.get("duration", 0),
                "status": detail.get("outcome", "unknown"),
            }
            for result in self.results
            for detail in result.get("details", [])
        )
        return nlargest(limit, rows, key=lambda row: row["duration"])

    def export_json(self) -> dict[str, Any]:
        """
        Export results as JSON.

        Returns:
            Dictionary with all results and summary
        """
        return {
            'summary': self.get_summary(),
            'results': deepcopy(self.results),
            'failed_tests': self.get_failed_tests(),
            'category_summary': self.get_category_summary(),
            'slowest_tests': self.get_slowest_tests(),
            'start_time': self.start_time.isoformat() if self.start_time else None,
            'end_time': self.end_time.isoformat() if self.end_time else None
        }

    def export_html(self) -> str:
        """
        Export results as HTML report.

        Returns:
            HTML string
        """
        summary = self.get_summary()
        status_color = STATUS_COLORS.get(summary['status'], DEFAULT_STATUS_COLOR)

        return (
            self._render_html_head(status_color)
            + self._render_html_header(summary)
            + self._render_summary_cards(summary)
            + self._render_test_list()
        )

    @staticmethod
    def _render_html_head(status_color: str) -> str:
        """Render the HTML document head including the stylesheet."""
        css = REPORT_CSS_TEMPLATE.format(
            status_color=status_color,
            passed=INDICATOR_PASSED,
            failed=INDICATOR_FAILED,
            skipped=INDICATOR_SKIPPED,
        )
        return f"""
<!DOCTYPE html>
<html lang="en">
<head>
    <meta charset="utf-8">
    <title>CrawlLama Test Report</title>
    <style>
{css}
    </style>
</head>
<body>
"""

    @staticmethod
    def _render_html_header(summary: dict[str, Any]) -> str:
        """Render the report header with timestamp and status badge."""
        timestamp = datetime.now().strftime('%Y-%m-%d %H:%M:%S')
        return f"""    <div class="header">
        <h1>🦙 CrawlLama Test Report</h1>
        <p>Generated: {timestamp}</p>
        <p>Status: <span class="status-badge">{summary['status'].upper()}</span></p>
    </div>

"""

    @staticmethod
    def _render_summary_cards(summary: dict[str, Any]) -> str:
        """Render the grid of summary statistic cards."""
        return f"""    <div class="summary">
        <div class="card">
            <h3>Total Tests</h3>
            <div class="value">{summary['total_tests']}</div>
        </div>
        <div class="card">
            <h3>Passed</h3>
            <div class="value passed">{summary['passed']}</div>
        </div>
        <div class="card">
            <h3>Failed</h3>
            <div class="value failed">{summary['failed']}</div>
        </div>
        <div class="card">
            <h3>Skipped</h3>
            <div class="value skipped">{summary['skipped']}</div>
        </div>
        <div class="card">
            <h3>Pass Rate</h3>
            <div class="value">{summary['pass_rate']:.1f}%</div>
        </div>
        <div class="card">
            <h3>Duration</h3>
            <div class="value">{summary['duration']:.1f}s</div>
        </div>
    </div>

"""

    def _render_test_list(self) -> str:
        """Render the per-file test result list and close the document."""
        items = ''.join(self._render_test_item(result) for result in self.results)
        return f"""    <div class="test-list">
        <h2>Test Results</h2>
{items}
    </div>
</body>
</html>
"""

    @staticmethod
    def _render_test_item(result: dict[str, Any]) -> str:
        """Render a single per-file result entry."""
        status = result.get('status', 'unknown')
        filename = html.escape(str(result['test_file']['filename']))
        passed = result.get('passed', 0)
        failed = _failed_count(result)
        label = html.escape(str(status).upper())
        skipped = result.get('skipped', 0)
        duration = result.get('duration', 0)

        # A crashed or timed-out file is a failure, not a grey "skipped" entry
        status_class = ('passed' if status == 'passed'
                        else 'failed' if status in FAILED_STATUSES else 'skipped')

        return f"""
        <div class="test-item">
            <strong class="{status_class}">{filename}</strong> -
            {label} · Passed: {passed}, Failed: {failed}, Skipped: {skipped}
            ({duration:.2f}s)
        </div>
"""


if __name__ == "__main__":
    # Test the parser
    parser = ResultParser()

    # Add some dummy results
    parser.add_result({
        'test_file': {'filename': 'test_example.py', 'category': 'unit'},
        'status': 'passed',
        'duration': 1.5,
        'passed': 3,
        'failed': 0,
        'skipped': 0,
        'total': 3,
        'details': []
    })

    summary = parser.get_summary()
    print(f"Summary: {summary}")
