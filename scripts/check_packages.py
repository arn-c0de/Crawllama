#!/usr/bin/env python3
"""Write or verify the dependency review list from this checkout's pyproject.toml."""

import argparse
import re
import sys
import tomllib
from pathlib import Path

PYPROJECT_FILE = Path(__file__).resolve().parents[1] / "pyproject.toml"
OUTPUT_FILE = Path("packages_to_check.txt")
PROJECT_NAME = "crawllama"
RE_REQUIREMENT = re.compile(r"^[A-Za-z0-9_][A-Za-z0-9_.-]*")


def _canonical_name(name: str) -> str:
    """Compare distribution names using Python package name normalization."""
    return re.sub(r"[-_.]+", "-", name).lower()


def normalize(req: str, project_name: str = PROJECT_NAME) -> str | None:
    """Strip environment markers and skip self-referential aggregate extras."""
    req = req.partition(";")[0].strip()
    match = RE_REQUIREMENT.match(req)
    if not match or _canonical_name(match.group()) == _canonical_name(project_name):
        return None
    return req


def extract_packages(pyproject: Path) -> tuple[list[str], list[str]]:
    """Collect core, then extras and uv pins, keeping the first spelling of each requirement."""
    with pyproject.open("rb") as source:
        data = tomllib.load(source)
    project = data.get("project", {})
    name = project.get("name", PROJECT_NAME)
    uv = data.get("tool", {}).get("uv", {})
    core: list[str] = []
    optional: list[str] = []
    seen: set[str] = set()

    groups = [
        project.get("dependencies", []),
        *project.get("optional-dependencies", {}).values(),
        uv.get("override-dependencies", []),
        uv.get("constraint-dependencies", []),
    ]
    for index, group in enumerate(groups):
        target = core if index == 0 else optional
        for req in group:
            entry = normalize(req, name)
            if entry is None:
                continue
            # Keep different extras, bounds and direct references for the same package.
            key = RE_REQUIREMENT.sub(lambda match: _canonical_name(match.group()), entry)
            if key not in seen:
                seen.add(key)
                target.append(entry)
    return core, optional


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=OUTPUT_FILE, help="List path (default: %(default)s)")
    parser.add_argument("--check", action="store_true", help="Fail if the list is missing or stale, without writing")
    args = parser.parse_args(argv)

    try:
        core, optional = extract_packages(PYPROJECT_FILE)
        packages = core + optional
        expected = "".join(f"{entry}\n" for entry in packages)
        if args.check:
            if args.output.read_text(encoding="utf-8") != expected:
                print(f"Package list out of date: {args.output}", file=sys.stderr)
                return 1
            print(f"Verified {len(packages)} packages in: {args.output}")
        else:
            args.output.write_text(expected, encoding="utf-8")
            print(f"Written {len(packages)} packages to: {args.output}")
    except (OSError, ValueError) as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
