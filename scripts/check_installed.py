"""Verify installed requirements and ChromaDB's temporary JSON replacement."""

import subprocess
import sys
from importlib.metadata import PackageNotFoundError, distribution

# uv pip check reads wheel metadata and cannot see the import alias.
# Fail closed if ChromaDB changes its requirement or any other check fails.
_CHROMA_REQUIREMENT = [
    "Found 1 incompatibility",
    "The package `chromadb` requires `orjson>=3.9.12`, but it's not installed",
]


def main() -> int:
    try:
        distribution("orjson")
    except PackageNotFoundError:
        pass
    else:
        print("Unexpected orjson distribution installed", file=sys.stderr)
        return 1

    import meteorjson
    from chromadb.api import base_http_client

    if base_http_client.json is not meteorjson:
        print("ChromaDB did not load meteorjson", file=sys.stderr)
        return 1

    check = subprocess.run(
        ["uv", "pip", "check", "--python", sys.executable, "--quiet", "--color", "never"],
        stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
    )
    if check.returncode == 1 and check.stdout.splitlines() == _CHROMA_REQUIREMENT:
        print("Verified ChromaDB uses meteorjson for its orjson requirement.")
        return 0
    sys.stderr.write(check.stdout)
    return check.returncode


if __name__ == "__main__":
    sys.exit(main())
