#!/usr/bin/env python3
"""Count error-level findings in a CodeQL SARIF report (used by the git hooks).

A result without its own ``level`` takes the level of its rule, so searching the
file for the text "error" is not reliable.

Exit codes: 0 no error-level findings, 1 findings, 2 report missing or unreadable.
"""
import json
import sys


def _rules(run: dict) -> dict[str, str]:
    """Rule id -> default level, for the driver and its extensions (query packs)."""
    tool = run.get("tool", {})
    levels = {}
    for component in [tool.get("driver", {}), *tool.get("extensions", [])]:
        for rule in component.get("rules", []):
            levels[rule.get("id")] = rule.get("defaultConfiguration", {}).get("level", "warning")
    return levels


def count_errors(report: dict) -> int:
    count = 0
    for run in report["runs"]:
        levels = _rules(run)
        for result in run.get("results", []):
            rule_id = result.get("ruleId") or result.get("rule", {}).get("id")
            if (result.get("level") or levels.get(rule_id, "warning")) == "error":
                count += 1
    return count


def main(argv: list[str]) -> int:
    if len(argv) != 2:
        print("Usage: check_sarif.py REPORT.sarif", file=sys.stderr)
        return 2
    try:
        with open(argv[1], encoding="utf-8") as stream:
            errors = count_errors(json.load(stream))
    except (OSError, ValueError, KeyError, TypeError, AttributeError) as error:
        print(f"ERROR: cannot read {argv[1]} ({type(error).__name__})", file=sys.stderr)
        return 2
    print(f"Error-level findings: {errors}")
    return 1 if errors else 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
