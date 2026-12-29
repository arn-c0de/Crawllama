"""Atomic, owner-only writes for files that hold queries, results or PII."""
import json
import os
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from tempfile import NamedTemporaryFile
from typing import NamedTuple, TextIO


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


class FileRevision(NamedTuple):
    device: int
    inode: int
    modified_ns: int
    size: int


def _revision(stat: os.stat_result) -> FileRevision:
    """Distinguish atomic replacements even when size and timestamp match."""
    return FileRevision(stat.st_dev, stat.st_ino, stat.st_mtime_ns, stat.st_size)


def file_revision(path: str | Path) -> FileRevision | None:
    """A missing file is distinct from a failed permission or I/O check."""
    try:
        return _revision(os.stat(path))
    except FileNotFoundError:
        return None


def read_private_json(path: str | Path) -> tuple[object, FileRevision]:
    """Pair JSON with the version of the open file, even if its path changes."""
    with open(path, encoding="utf-8") as stream:
        return json.load(stream), _revision(os.fstat(stream.fileno()))


def write_private_json(path: str | Path, data: object) -> FileRevision:
    """Publish JSON atomically and return the revision of the file we wrote."""
    with private_file_writer(path) as stream:
        json.dump(data, stream, indent=2, ensure_ascii=False)
        stream.flush()
        revision = _revision(os.fstat(stream.fileno()))
    return revision


def chmod_quietly(path: str | Path, mode: int = 0o600) -> None:
    """Best-effort chmod: some filesystems (FAT/NTFS mounts, Windows) refuse it."""
    try:
        os.chmod(path, mode)
    except OSError:
        pass


def create_owner_only(path: str | Path) -> None:
    """Create *path* owner-only (0o600) if it is missing; an existing file is kept."""
    try:
        os.close(os.open(path, os.O_CREAT | os.O_WRONLY | os.O_APPEND, 0o600))
    except OSError:  # unsupported filesystem / Windows
        pass


def ensure_private_file(path: str | Path) -> None:
    """Replace the destination with an empty owner-only file."""
    with private_file_writer(path):
        pass
