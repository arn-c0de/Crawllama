"""Atomic, owner-only writes for files that hold queries, results or PII."""
import os
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from tempfile import NamedTemporaryFile
from typing import TextIO


@contextmanager
def private_file_writer(path: str | Path) -> Iterator[TextIO]:
    """Publish the complete UTF-8 file only after the writer closes successfully."""
    stream = NamedTemporaryFile(
        mode="w", encoding="utf-8", dir=Path(path).parent, suffix=".tmp", delete=False
    )
    temporary = Path(stream.name)
    try:
        with stream:
            yield stream
        os.replace(temporary, path)
    except BaseException:
        temporary.unlink(missing_ok=True)
        raise


def ensure_private_file(path: str | Path) -> None:
    """Replace the destination with an empty owner-only file."""
    with private_file_writer(path):
        pass
