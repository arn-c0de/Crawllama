"""Test Runner - Executes pytest tests and provides results."""

import contextlib
import importlib.util
import json
import os
import re
import subprocess  # nosec B404 - only runs pytest via a fixed argv list (no shell, no user input); see _execute_pytest
import sys
import tempfile
import time
from collections.abc import Callable
from concurrent.futures import FIRST_COMPLETED, Future, ThreadPoolExecutor, wait
from pathlib import Path
from threading import Lock
from typing import Any

PROJECT_ROOT = Path(__file__).parent.parent.parent

# Output caps for the diagnostics attached to a result
MAX_STDERR_CHARS = 2000
MAX_STDOUT_CHARS = 5000
MAX_STDERR_LINES = 15
MAX_ERROR_LINES = 30

_SUMMARY_ITEM = r'\d+ (?:passed|failed|skipped|errors?|deselected|xfailed|xpassed|warnings?|reruns?)'
# Quiet mode omits the surrounding equals signs. Long runs add a clock duration.
_SUMMARY_LINE = re.compile(
    rf'^(?:=+ )?({_SUMMARY_ITEM}(?:, {_SUMMARY_ITEM})*) in \d+(?:\.\d+)?s'
    r'(?: \([\d:]+\))?(?: =+)?\r?$',
    re.MULTILINE,
)
_SUMMARY_PART = re.compile(r'(\d+) (passed|failed|skipped|errors?|xfailed|xpassed)\b')
_ANSI_COLOR = re.compile(r'\x1b\[[\d;]*m')
# One verbose result line. Class-based ("f.py::TestX::test_y"), parametrized
# ("test_y[1]") and Windows paths must match too.
_TEST_RESULT_LINE = re.compile(
    r'(\S+?\.py)(?:::\w+)*::(test_[^\s\[]+(?:\[[^\]]*\])?)\s+(PASSED|FAILED|SKIPPED|ERROR)',
    re.MULTILINE,
)


def _summary_counts(stdout: str) -> dict[str, int] | None:
    """Outcome counts from pytest's final summary line, or None if absent."""
    lines = _SUMMARY_LINE.findall(_ANSI_COLOR.sub('', stdout))
    if not lines:
        return None
    counts: dict[str, int] = {}
    for number, outcome in _SUMMARY_PART.findall(lines[-1]):
        key = 'error' if outcome.startswith('error') else outcome
        counts[key] = counts.get(key, 0) + int(number)
    return counts


class TestRunner:
    """Executes tests using pytest and provides real-time results."""

    __test__ = False  # Also imported into pytest modules under its original name.

    # Per-file execution timeout. Network-dependent OSINT integration tests
    # (DNS/MX/geolocation/SSL lookups) routinely need 40s+, so the cap has to
    # leave headroom above that while still bounding a genuinely hung test.
    DEFAULT_TIMEOUT = 120

    def __init__(self, max_workers: int = 4, use_json_report: bool = True,
                 timeout: int | None = None):
        """
        Initialize TestRunner.

        Args:
            max_workers: Maximum number of parallel test executions
            use_json_report: Whether to use pytest-json-report (requires plugin)
            timeout: Per-file execution timeout in seconds. Falls back to the
                CRAWLLAMA_TEST_TIMEOUT env var, then DEFAULT_TIMEOUT.
        """
        self.max_workers = max_workers
        self.running_tests: dict[str, int] = {}
        self.lock = Lock()
        self.stop_requested = False
        if use_json_report and importlib.util.find_spec("pytest_jsonreport") is None:
            use_json_report = False
        self.use_json_report = use_json_report
        self.timeout = self._resolve_timeout(timeout)
        self.venv_python = self._get_venv_python()

        # Print debug info
        print(f"[TestRunner] Using Python: {self.venv_python or 'system python'}")
        print(f"[TestRunner] JSON Report: {'enabled' if self.use_json_report else 'disabled'}")
        print(f"[TestRunner] Per-file timeout: {self.timeout}s")

    def _resolve_timeout(self, timeout: int | None) -> int:
        """Resolve the per-file timeout from arg, env var, or default."""
        if timeout is not None:
            return timeout
        env_timeout = os.environ.get("CRAWLLAMA_TEST_TIMEOUT")
        if env_timeout:
            try:
                return int(env_timeout)
            except ValueError:
                print(f"[TestRunner] Invalid CRAWLLAMA_TEST_TIMEOUT={env_timeout!r}, using default")
        return self.DEFAULT_TIMEOUT

    def _get_venv_python(self) -> str | None:
        """
        Detect virtual environment Python interpreter.

        Returns:
            Path to venv Python or None
        """
        # Check for venv directory. Prefer the uv-managed .venv; fall back to a
        # legacy venv/ for environments created before the uv migration.
        venv_paths = [
            PROJECT_ROOT / ".venv" / "Scripts" / "python.exe",  # Windows (uv)
            PROJECT_ROOT / ".venv" / "bin" / "python",  # Unix (uv)
            PROJECT_ROOT / "venv" / "Scripts" / "python.exe",  # Windows (legacy)
            PROJECT_ROOT / "venv" / "bin" / "python",  # Unix (legacy)
        ]

        for venv_path in venv_paths:
            if venv_path.exists():
                return str(venv_path)

        # Check if we're already running in a venv
        if hasattr(sys, 'real_prefix') or (hasattr(sys, 'base_prefix') and sys.base_prefix != sys.prefix):
            return sys.executable

        return None

    def run_all_tests(self, test_files: list[dict[str, Any]],
                     callback: Callable | None = None,
                     parallel: bool = False) -> list[dict[str, Any]]:
        """
        Run all test files.

        Args:
            test_files: List of test file information
            callback: Optional callback for progress updates
            parallel: Whether to run tests in parallel

        Returns:
            List of test results
        """
        self.stop_requested = False
        results = []

        def deliver(result: dict[str, Any]) -> None:
            results.append(result)
            if callback:
                callback(result)

        if parallel:
            remaining = iter(test_files)
            pending: dict[Future[dict[str, Any]], dict[str, Any]] = {}
            with ThreadPoolExecutor(max_workers=self.max_workers) as executor:
                while True:
                    while not self.stop_requested and len(pending) < self.max_workers:
                        test = next(remaining, None)
                        if test is None:
                            break
                        pending[executor.submit(self._run_test_file, test)] = test
                    if not pending:
                        break
                    done, _ = wait(pending, return_when=FIRST_COMPLETED)
                    for future in done:
                        test = pending.pop(future)
                        try:
                            result = future.result()
                        except Exception as exc:
                            result = self._create_error_result(test, str(exc))
                        # Progress errors belong to the UI, never to pytest.
                        deliver(result)
        else:
            for test in test_files:
                if self.stop_requested:
                    break

                deliver(self._run_test_file(test))

        return results

    def run_single_test(self, test_file: dict[str, Any],
                       test_function: str | None = None,
                       callback: Callable | None = None) -> dict[str, Any]:
        """
        Run a single test file or specific test function.

        Args:
            test_file: Test file information
            test_function: Optional specific test function to run
            callback: Optional callback for progress updates

        Returns:
            Test result dictionary
        """
        self.stop_requested = False
        if test_function:
            test_file = {**test_file, "function_count": 1}
        result = self._run_test_file(test_file, test_function)

        if callback:
            callback(result)

        return result

    def _run_test_file(self, test_file: dict[str, Any],
                      test_function: str | None = None) -> dict[str, Any]:
        """
        Run a single test file using pytest.

        Args:
            test_file: Test file information
            test_function: Optional specific test function

        Returns:
            Test result dictionary
        """
        filepath = test_file['file']

        with self.lock:
            self.running_tests[filepath] = self.running_tests.get(filepath, 0) + 1

        start = time.monotonic()
        json_file = ""
        try:
            if self.use_json_report:
                with tempfile.NamedTemporaryFile(suffix=".json", delete=False) as report:
                    json_file = report.name

            if test_function and "::" not in test_function:
                for func in test_file.get("functions", []):
                    if func.get("name") == test_function and func.get("node_id"):
                        test_function = func["node_id"]
                        break
            cmd = self._build_pytest_command(filepath, json_file, test_function)
            result = self._execute_pytest(cmd, filepath)
            return self._parse_run_result(test_file, result, time.monotonic() - start, json_file, cmd)
        except subprocess.TimeoutExpired:
            return self._create_timeout_result(test_file, time.monotonic() - start)
        except Exception as exc:
            return self._create_error_result(test_file, str(exc), time.monotonic() - start)
        finally:
            self._cleanup_after_run(filepath, json_file)

    def _execute_pytest(self, cmd: list[str],
                        filepath: str) -> subprocess.CompletedProcess:
        """Run the pytest subprocess from the project root."""
        print(f"[TestRunner] Starting test execution for {filepath}")
        result = subprocess.run(  # nosec B603 - cmd is a fixed argv list (venv python + pytest args), no shell, no untrusted input
            cmd,
            capture_output=True,
            text=True,
            timeout=self.timeout,
            cwd=PROJECT_ROOT
        )
        print(f"[TestRunner] Test completed with return code: {result.returncode}")
        return result

    def _build_pytest_command(self, filepath: str, json_file: str,
                              test_function: str | None) -> list[str]:
        """Build the pytest command line for a test file."""
        cmd = [
            self.venv_python or sys.executable,
            "-m", "pytest",
            filepath,
            "-v",
            "--tb=short"
        ]

        if self.use_json_report:
            cmd.extend([
                "--json-report",
                f"--json-report-file={json_file}",
                "--json-report-omit=log"
            ])

        if test_function:
            cmd[3] = f"{filepath}::{test_function}"

        return cmd

    def _parse_run_result(self, test_file: dict[str, Any],
                          result: subprocess.CompletedProcess,
                          duration: float, json_file: str,
                          cmd: list[str]) -> dict[str, Any]:
        """Parse a completed pytest run, preferring the JSON report."""
        def parse_text() -> dict[str, Any]:
            return self._parse_text_output(
                test_file, result.stdout, result.stderr,
                duration, result.returncode
            )

        if not self.use_json_report:
            # Text-only mode - just parse text output
            print("[TestRunner] Parsing text output (JSON report disabled)")
            return parse_text()

        if os.path.exists(json_file) and os.path.getsize(json_file) > 0:
            try:
                with open(json_file, encoding='utf-8') as f:
                    json_data = json.load(f)

                return self._parse_json_report(
                    test_file, json_data, duration, result.returncode
                )
            except (OSError, ValueError, TypeError, AttributeError, RecursionError) as exc:
                test_result = parse_text()
                test_result["error"] = f"JSON report unavailable ({type(exc).__name__})"
                return test_result

        # JSON file missing or empty - parse text and attach diagnostics
        test_result = parse_text()
        test_result['error'] = self._build_missing_report_diagnostics(
            json_file, cmd, result
        )
        return test_result

    @staticmethod
    def _build_missing_report_diagnostics(
            json_file: str, cmd: list[str],
            result: subprocess.CompletedProcess) -> str:
        """Build diagnostic info for a missing or empty JSON report."""
        error_details = []
        if not os.path.exists(json_file):
            error_details.append("JSON report not created by pytest")
        elif os.path.getsize(json_file) == 0:
            error_details.append("JSON report is empty")

        error_details.append(f"\nCommand: {' '.join(cmd)}")
        error_details.append(f"Return code: {result.returncode}")

        if result.stderr:
            error_details.append(f"\nSTDERR:\n{result.stderr[:MAX_STDERR_CHARS]}")
        if result.stdout:
            error_details.append(f"\nSTDOUT:\n{result.stdout[:MAX_STDOUT_CHARS]}")

        return '\n'.join(error_details)

    @staticmethod
    def _create_timeout_result(test_file: dict[str, Any],
                               duration: float) -> dict[str, Any]:
        """Create a result dictionary for a timed-out test file."""
        return TestRunner._crash_result(
            test_file, 'timeout', duration, 0, f'Test execution timeout (>{duration:.1f}s)'
        )

    @staticmethod
    def _crash_result(test_file: dict[str, Any], status: str, duration: float,
                      failed: int, error: str) -> dict[str, Any]:
        """Result of a file whose run broke (no per-test verdicts)."""
        return {
            'test_file': test_file,
            'status': status,
            'duration': duration,
            'passed': 0,
            'failed': failed,
            'skipped': 0,
            'total': test_file['function_count'],
            'error': error,
            'details': []
        }

    def _cleanup_after_run(self, filepath: str, json_file: str):
        """Unregister the running test and remove the temp JSON report."""
        with self.lock:
            active = self.running_tests.get(filepath, 0)
            if active > 1:
                self.running_tests[filepath] = active - 1
            else:
                self.running_tests.pop(filepath, None)

        if json_file:
            with contextlib.suppress(OSError):
                os.unlink(json_file)

    def _parse_json_report(self, test_file: dict[str, Any],
                          json_data: dict[str, Any],
                          duration: float,
                          returncode: int) -> dict[str, Any]:
        """Parse pytest JSON report."""
        summary = json_data.get("summary")
        if not isinstance(summary, dict) or not summary:
            raise ValueError("Missing summary")
        for field in ("passed", "failed", "error", "skipped", "xfailed", "xpassed", "total"):
            value = summary.get(field, 0)
            if type(value) is not int or value < 0:
                raise ValueError("Invalid outcome count")
        tests = json_data.get("tests", [])
        passed, failed, skipped, errors = self._display_counts(summary)
        status = self._determine_status(returncode, passed, failed, errors, skipped)

        details = [self._json_detail(test) for test in tests]

        return {
            'test_file': test_file,
            'status': status,
            'duration': duration,
            'passed': passed,
            'failed': failed,
            'test_errors': errors,
            'skipped': skipped,
            'total': summary.get('total', passed + failed + skipped + errors),
            'details': details
        }

    @staticmethod
    def _json_detail(test: dict[str, Any]) -> dict[str, Any]:
        """pytest-json-report stores durations and diagnostics on individual phases."""
        phases = [(name, test[name]) for name in ("setup", "call", "teardown") if name in test]
        duration = test.get("duration")
        if duration is None:
            duration = sum(phase.get("duration", 0) for _, phase in phases)
        detail = {
            "name": test.get("nodeid", "").split("::")[-1],
            "outcome": test.get("outcome", "unknown"),
            "duration": duration,
            "call": test.get("call", {}),
        }
        for name, phase in phases:
            if phase.get("outcome") == "failed":
                detail["outcome"] = "failed" if name == "call" else "error"
                detail["phase"] = name
                detail["error_message"] = phase.get("longrepr", "Unknown error")
                detail["traceback"] = phase.get("crash", {}).get("message", "")
                break
        if detail["outcome"] in ("failed", "error", "skipped"):
            detail.setdefault("error_message", detail["call"].get("longrepr", "Unknown error"))
        return detail

    def _parse_text_output(self, test_file: dict[str, Any],
                          stdout: str, stderr: str,
                          duration: float, returncode: int) -> dict[str, Any]:
        """Fallback parser for text output."""
        summary = _summary_counts(stdout)
        passed, failed, skipped, errors = (
            self._display_counts(summary) if summary is not None else self._count_verdict_words(stdout)
        )
        details = self._extract_text_details(stdout)
        status = self._determine_status(returncode, passed, failed, errors, skipped)
        error_lines = self._collect_error_lines(stdout, stderr)

        result = {
            'test_file': test_file,
            'status': status,
            'duration': duration,
            'passed': passed,
            'failed': failed,
            'skipped': skipped,
            'test_errors': errors,
            'total': passed + failed + skipped + errors,
            'stdout': stdout,
            'stderr': stderr,
            'details': details
        }

        # Add error summary
        if error_lines:
            result['error'] = '\n'.join(error_lines[:MAX_ERROR_LINES])

        return result

    @staticmethod
    def _display_counts(summary: dict[str, int]) -> tuple[int, int, int, int]:
        """Map pytest verdicts onto the four counters available in the dashboard."""
        return (
            summary.get("passed", 0) + summary.get("xpassed", 0),
            summary.get("failed", 0),
            summary.get("skipped", 0) + summary.get("xfailed", 0),
            summary.get("error", 0),
        )

    @staticmethod
    def _count_text_outcomes(stdout: str) -> tuple[int, int, int, int]:
        """Count passed/failed/skipped/error outcomes in pytest text output."""
        # pytest's final line ("== 3 passed, 1 failed, 2 errors in 1.2s ==")
        # is authoritative; counting " FAILED" etc. also hit those words in
        # captured output and assertion messages
        summary = _summary_counts(stdout)
        if summary is not None:
            return (summary.get('passed', 0), summary.get('failed', 0),
                    summary.get('skipped', 0), summary.get('error', 0))
        return TestRunner._count_verdict_words(stdout)

    @staticmethod
    def _count_verdict_words(stdout: str) -> tuple[int, int, int, int]:
        """Count verdict words when the output has no summary line (truncated run)."""
        # "--color=yes" puts the colour code between the space and the verdict.
        stdout = _ANSI_COLOR.sub('', stdout)

        def count(word: str) -> int:
            found = stdout.count(f' {word}')
            # Also check for percentage indicators (e.g., "PASSED [ 5%]")
            # This helps when output is truncated
            if found == 0 and word in stdout:
                found = len(re.findall(rf'{word}\s+\[\s*\d+%\]', stdout))
            return found

        return count('PASSED'), count('FAILED'), count('SKIPPED'), stdout.count(' ERROR')

    @staticmethod
    def _extract_text_details(stdout: str) -> list[dict[str, Any]]:
        """Extract per-test detail entries from pytest text output."""
        return [
            {
                'name': test_name,
                'outcome': outcome.lower(),
                'duration': 0,  # Not available in text output
                'call': {}
            }
            for _file_part, test_name, outcome in _TEST_RESULT_LINE.findall(stdout)
        ]

    @staticmethod
    def _determine_status(returncode: int, passed: int, failed: int, errors: int, skipped: int) -> str:
        """A partial report cannot turn an interrupted or broken run green."""
        if errors or returncode not in (0, 1):
            return "error"
        if failed:
            return "failed"
        if returncode:
            return "error"
        if passed:
            return "passed"
        return "skipped" if skipped else "error"

    @staticmethod
    def _collect_error_lines(stdout: str, stderr: str) -> list[str]:
        """Collect human-readable error lines from pytest output."""
        error_lines = []

        # Look for pytest-json-report missing error
        if 'pytest: error: unrecognized arguments: --json-report' in stderr:
            error_lines.append("pytest-json-report plugin not installed!")
            error_lines.append("Install with: pip install pytest-json-report")

        # Look for import errors
        if 'ImportError' in stderr or 'ModuleNotFoundError' in stderr:
            error_lines.append("Module Import Error:")
            error_lines.extend(
                line.strip() for line in stderr.split('\n')
                if 'Error' in line or 'import' in line.lower()
            )

        # Look for other errors in stderr
        elif stderr.strip():
            error_lines.append("STDERR:")
            error_lines.extend(stderr.strip().split('\n')[:MAX_STDERR_LINES])

        # Look for assertion errors or exceptions in stdout
        if 'AssertionError' in stdout or 'Error' in stdout or 'FAILED' in stdout:
            failed_section = False
            for line in stdout.split('\n'):
                if 'FAILED' in line:
                    failed_section = True
                    error_lines.append(line.strip())
                elif failed_section and ('AssertionError' in line or 'Error:' in line or line.strip().startswith('>')):
                    error_lines.append(line.strip())
                    if len(error_lines) > MAX_ERROR_LINES:
                        break

        return error_lines

    def _create_error_result(self, test_file: dict[str, Any],
                            error: str, duration: float = 0) -> dict[str, Any]:
        """Create an error result."""
        return self._crash_result(test_file, 'error', duration, test_file['function_count'], error)

    def stop(self):
        """Request to stop running tests."""
        self.stop_requested = True


if __name__ == "__main__":
    # Test the runner
    from test_collector import TestCollector

    collector = TestCollector()
    tests = collector.discover_tests()

    if tests:
        runner = TestRunner()
        print(f"Running test: {tests[0]['filename']}")

        result = runner.run_single_test(tests[0])
        print(f"Status: {result['status']}")
        print(f"Duration: {result['duration']:.2f}s")
        print(f"Passed: {result['passed']}, Failed: {result['failed']}, Skipped: {result['skipped']}")
