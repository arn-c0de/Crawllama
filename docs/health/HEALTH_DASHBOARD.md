# CrawlLama Health Dashboard

> **Status:** Current | **Version:** v1.4.12 | **Last Updated:** 2027-01-01 | **Last Reviewed:** 2027-01-01

**Navigation:** [Home](../../README.md) | [Docs](../README.md) | [Health Monitoring](HEALTH_MONITORING.md) | [Features](HEALTH_FEATURES.md) | [Starter](DASHBOARD_STARTER.md)

The Tkinter test dashboard finds, runs and reports the project's tests. For system metrics, use the [live monitor](HEALTH_MONITORING.md).

```bash
uv run python scripts/health-dashboard.py --tests
```

Requirements, Tkinter installation and the starter scripts: [Quick Start](DASHBOARD_STARTER.md).

## Controls

| Control | Function |
|---------|----------|
| Test tree | Tests grouped by category. Double-click a test to run it |
| Status cards | Passed, failed, skipped, duration |
| Run All Tests / Run Selected | Start tests |
| Stop | Starts no further files. Running pytest processes finish or reach their timeout |
| Parallel Execution | Runs up to 4 files at once. Off by default, because some tests can conflict |
| Refresh / Clear | Reload the test list / clear the results |
| Export | Save results as JSON or HTML (also in the File menu) |
| Progress panel | Current test and counts |
| Log viewer | Errors and tracebacks, with Copy and Export as text |

Each test file has a timeout of 120 seconds. Set the environment variable `CRAWLLAMA_TEST_TIMEOUT` (seconds) to change it.

## Test Categories

The dashboard finds `test_*.py` files directly in `tests/` and in the category folders. The folder decides the category. For files directly in `tests/`, keywords in the file name decide.

| Category | Folder | File name keywords |
|----------|--------|--------------------|
| Unit | `tests/unit/` | `cache`, `llm_client`, `rate_limiter`, `domain_blacklist`, `safe_fetch` |
| Integration | `tests/integration/` | `integration`, `web_search` |
| OSINT | `tests/osint/` | `osint`, `ddgs`, `social` |
| Quality | `tests/quality/` | `hallucination`, `hallu`, `quality`, `scoring` |
| Robustness | `tests/robustness/` | `robustness`, `error_simulation`, `fallback_manager` |
| Multihop | `tests/multihop/` | `multihop_reasoning` |
| Security | `tests/security/` | `security`, `ssrf`, `xss`, `prompt_injection`, `path_traversal`, `api_key` |
| Arena | `tests/arena/` | None |
| Other | `tests/other/` | Everything else |

Other folders, such as `tests/frontend/`, are not scanned. Add categories in `core/health/test_collector.py`.

## Results

- Results come from the pytest text output. In Python, `TestRunner(use_json_report=True)` uses `pytest-json-report` and falls back to text if the plugin is missing or the report is invalid.
- Setup errors and timeouts count as failures. A partial report cannot turn an unsuccessful pytest run into a success.
- Expected failures count as skipped, and non-strict unexpected passes as passed.
- Durations include setup, execution and teardown if pytest reports them separately.
- A collection error or timeout without a single test result is listed for the whole file.

## Exports

The JSON export contains `summary` (counts, pass rate, duration, status), `results`, `failed_tests`, `category_summary`, `slowest_tests`, `start_time` and `end_time`. The HTML report contains the summary and the test list. Existing reports cannot be loaded into the dashboard.

Exports replace the target file only after a complete write and are readable only by the owner on POSIX systems. **Logs and JSON reports can contain captured test data. Review them before sharing.**

## Code

`core/health/`: `dashboard.py` (window), `test_collector.py` (discovery), `test_runner.py` (pytest processes), `result_parser.py` (statistics and exports), `theme.py` and `palette.py` (colors), `widgets/` (tree, cards, progress, log viewer).

## Troubleshooting

| Problem | Solution |
|---------|----------|
| No tests found | Check `tests/`, then run `uv run python -c "from core.health import TestCollector; print(len(TestCollector().discover_tests()))"` |
| `pytest` or `tkinter` missing | See [Setup](DASHBOARD_STARTER.md#setup) |
| Tests hang | Press Stop and wait for the timeout, then check the test |
| A test fails only in the dashboard | Compare with `uv run pytest tests/unit/test_cache.py -v` |

Help: [GitHub Issues](https://github.com/arn-c0de/Crawllama/issues), [crawllama.support@protonmail.com](mailto:crawllama.support@protonmail.com)
