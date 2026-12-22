#!/usr/bin/env python3
"""Check codeql-results.sarif for high-severity issues excluding known false positives.
Excludes: py/weak-sensitive-data-hashing and any findings in paths matching 'tests/'.
Exits 0 when no issues (success), 1 when one or more relevant issues found.
"""
import json
import sys
from pathlib import Path

SARIF_FILE = Path('reports/codeql-results.sarif')
# Known false positive: the keyed hash only derives rate-limit identities
EXCLUDED_RULE = 'py/weak-sensitive-data-hashing'
EXCLUDED_PATH_PART = 'tests/'


def _physical_location(result: dict) -> dict:
    """The first physical location of a SARIF result, or an empty dict."""
    locations = result.get('locations') or [{}]
    return locations[0].get('physicalLocation', {})


def relevant_issues(data: dict) -> list[tuple]:
    """Return (rule, uri, line) for every error-level finding that is not excluded."""
    runs = data.get('runs')
    results = runs[0].get('results', []) if runs else []
    relevant = []
    for result in results:
        rule = result.get('ruleId')
        location = _physical_location(result)
        uri = location.get('artifactLocation', {}).get('uri', '')
        if result.get('level') == 'error' and rule != EXCLUDED_RULE and EXCLUDED_PATH_PART not in uri:
            relevant.append((rule, uri, location.get('region', {}).get('startLine')))
    return relevant


def main() -> int:
    if not SARIF_FILE.exists():
        print(f'ERROR: {SARIF_FILE.as_posix()} not found', file=sys.stderr)
        return 2

    try:
        data = json.loads(SARIF_FILE.read_text(encoding='utf-8'))
    except Exception as e:
        print('ERROR: failed to parse SARIF: ' + str(e), file=sys.stderr)
        return 2

    relevant = relevant_issues(data)
    if not relevant:
        print('✅ CodeQL security scan passed!')
        return 0

    print(f'❌ Found {len(relevant)} high severity security issues!')
    print('Review codeql-results.sarif for details')
    for rule, uri, line in relevant:
        print(f'- {rule} in {uri} at line {line}')
    print('To commit anyway, use: git commit --no-verify')
    return 1


if __name__ == '__main__':
    sys.exit(main())
