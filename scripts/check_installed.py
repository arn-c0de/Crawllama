"""Verify installed requirements and exclude retired dependencies."""

import subprocess
import sys
from importlib.metadata import PackageNotFoundError, distribution


def main() -> int:
    for name in ("chromadb", "orjson"):
        try:
            distribution(name)
        except PackageNotFoundError:
            continue
        print(f"Unexpected {name} distribution installed", file=sys.stderr)
        return 1

    return subprocess.run(
        ["uv", "pip", "check", "--python", sys.executable, "--quiet", "--color", "never"],
    ).returncode


if __name__ == "__main__":
    sys.exit(main())
