#!/usr/bin/env python3
"""Automated documentation quality and drift checker for CrawlLama.

Verifies all Markdown documentation under ``docs/`` plus root, package, and
wiki docs for:
- Standardized ``Status | Version | Last Updated | Last Reviewed`` header
- Valid H1 heading, balanced fenced code blocks, and clean Markdown tables
- Existing relative file/directory links and absence of U+FFFD characters
- Alignment of CLI flags registered in ``main.py`` with ``README.md``

Usage:
    uv run python scripts/check_docs.py
    uv run python scripts/check_docs.py --print-table
"""
from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent

EXTRA_DOCS = (
    "README.md",
    "CONTRIBUTING.md",
    "SECURITY.md",
    "REFACTORING_IDEAS.md",
    "core/osint/README.md",
    "arena/scenarios/README.md",
    "arena/scenarios/SCHEDULING.md",
    "wiki/Home.md",
    "wiki/API-Reference.md",
    "wiki/Architecture-Overview.md",
    "wiki/Plugin-Development.md",
)

HEADER_RE = re.compile(
    r"^> \*\*Status:\*\* (?P<status>[^|]+?)\s*\|\s*"
    r"\*\*Version:\*\* (?P<version>[^|]+?)\s*\|\s*"
    r"\*\*Last Updated:\*\* (?P<updated>\d{4}-\d{2}-\d{2})\s*\|\s*"
    r"\*\*Last Reviewed:\*\* (?P<reviewed>\d{4}-\d{2}-\d{2})$"
)
LINK_RE = re.compile(r"\[[^\]]+\]\(([^)#\s]+)(?:#[^)]*)?\)")
MERGED_TABLE_RE = re.compile(r"^#{1,6}\s+.*\|.*\|")
CLI_FLAG_RE = re.compile(r'parser\.add_argument\(\s*["\'](--[a-z0-9-]+)["\']')


def collect_doc_files(root: Path = REPO_ROOT) -> list[Path]:
    """Return sorted list of all tracked documentation files."""
    files = sorted((root / "docs").rglob("*.md"))
    for rel in EXTRA_DOCS:
        candidate = root / rel
        if candidate.is_file():
            files.append(candidate)
    return files


def extract_header(path: Path) -> dict[str, str] | None:
    """Parse the standardized metadata header from a doc file, if present."""
    lines = path.read_text(encoding="utf-8").splitlines()
    scan_limit = 8 if path.name == "README.md" else 5
    for line in lines[:scan_limit]:
        match = HEADER_RE.match(line.strip())
        if match:
            return {k: v.strip() for k, v in match.groupdict().items()}
    return None


def check_file(path: Path, root: Path = REPO_ROOT) -> list[str]:
    """Check one Markdown document and return a list of error strings."""
    errors: list[str] = []
    rel = path.relative_to(root).as_posix()
    text = path.read_text(encoding="utf-8")
    lines = text.splitlines()

    if not lines:
        return [f"{rel}: file is empty"]

    if path.name != "README.md" and not lines[0].startswith("# "):
        errors.append(f"{rel}:1: first line must be an H1 heading ('# ...')")

    if extract_header(path) is None:
        errors.append(
            f"{rel}: missing standardized header "
            "('> **Status:** ... | **Version:** ... | **Last Updated:** YYYY-MM-DD | **Last Reviewed:** YYYY-MM-DD')"
        )

    if "\ufffd" in text:
        errors.append(f"{rel}: contains corrupt UTF-8 replacement character (U+FFFD)")

    fence: str | None = None
    for idx, line in enumerate(lines, 1):
        stripped = line.strip()
        if fence is None:
            if stripped.startswith("````"):
                errors.append(f"{rel}:{idx}: unexpected 4-backtick code fence")
                fence = "````"
                continue
            if stripped.startswith("```"):
                fence = "```"
                continue
            if stripped.startswith("~~~"):
                fence = "~~~"
                continue
        else:
            if stripped.startswith(fence) and stripped.strip(fence[0]) == "":
                fence = None
            continue

        if MERGED_TABLE_RE.match(line):
            errors.append(f"{rel}:{idx}: heading merged with Markdown table")

        for match in LINK_RE.finditer(line):
            target = match.group(1).strip()
            if target.startswith(("http://", "https://", "mailto:")):
                continue
            resolved = (path.parent / target).resolve()
            if not resolved.exists():
                errors.append(f"{rel}:{idx}: broken relative link -> {target}")

    if fence is not None:
        errors.append(f"{rel}: unclosed fenced code block ({fence})")

    return errors


def check_cli_flags_documented(root: Path = REPO_ROOT) -> list[str]:
    """Ensure every CLI option registered in main.py appears in README.md."""
    main_py = root / "main.py"
    readme = root / "README.md"
    if not main_py.is_file() or not readme.is_file():
        return []
    flags = sorted(set(CLI_FLAG_RE.findall(main_py.read_text(encoding="utf-8"))))
    readme_text = readme.read_text(encoding="utf-8")
    return [
        f"README.md: CLI flag '{flag}' from main.py is not documented"
        for flag in flags
        if flag not in readme_text
    ]


def render_docs_status_table(root: Path = REPO_ROOT) -> str:
    """Render a Markdown status table for all files under docs/."""
    docs_dir = root / "docs"
    rows = [
        "| Document | Status | Version | Last Reviewed |",
        "|----------|--------|---------|---------------|",
    ]
    for path in sorted(docs_dir.rglob("*.md")):
        if path == docs_dir / "README.md":
            continue
        rel = path.relative_to(docs_dir).as_posix()
        meta = extract_header(path) or {
            "status": "Unknown",
            "version": "—",
            "reviewed": "—",
        }
        rows.append(
            f"| [{rel}]({rel}) | {meta['status']} | {meta['version']} | {meta['reviewed']} |"
        )
    return "\n".join(rows)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Verify CrawlLama documentation quality.")
    parser.add_argument(
        "--print-table",
        action="store_true",
        help="Print a Markdown status overview table for docs/ and exit",
    )
    args = parser.parse_args(argv)

    if args.print_table:
        print(render_docs_status_table())
        return 0

    files = collect_doc_files()
    errors: list[str] = []
    for path in files:
        errors.extend(check_file(path))
    errors.extend(check_cli_flags_documented())

    if errors:
        print(f"Documentation check FAILED ({len(errors)} issue(s)):", file=sys.stderr)
        for err in errors:
            print(f"  - {err}", file=sys.stderr)
        return 1

    print(f"Documentation check OK: {len(files)} files verified.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
