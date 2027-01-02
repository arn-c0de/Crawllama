"""Atomic, owner-only writes for files that hold queries, results or PII."""
import json
import math
import os
import sqlite3
from collections.abc import Iterator
from contextlib import ExitStack, closing, contextmanager, suppress
from itertools import count
from pathlib import Path
from stat import S_ISREG
from tempfile import NamedTemporaryFile
from threading import Lock, RLock
from typing import IO, Any, Literal, NamedTuple, TextIO, cast
from weakref import WeakValueDictionary

_PATH_LOCKS: WeakValueDictionary[Path, RLock] = WeakValueDictionary()
_LOCK_GUARD = Lock()


def path_lock(path: str | Path) -> RLock:
    """Share a reentrant lock across in-process users of one file or directory."""
    canonical = Path(path).resolve()
    with _LOCK_GUARD:
        return _PATH_LOCKS.setdefault(canonical, RLock())


@contextmanager
def _replacing(path: str | Path, mode: str, encoding: str | None = None) -> Iterator[IO]:
    """Write an owner-only temporary file that replaces *path* only on success."""
    stream = NamedTemporaryFile(  # noqa: SIM115 - entered below, so that a failure also removes the file
        mode=mode, encoding=encoding, dir=Path(path).parent, suffix=".tmp", delete=False
    )
    temporary = Path(stream.name)
    try:
        with stream:
            yield stream
        os.replace(temporary, path)
    except BaseException:
        temporary.unlink(missing_ok=True)
        raise


@contextmanager
def private_file_writer(path: str | Path) -> Iterator[TextIO]:
    """Publish the complete UTF-8 file only after the writer closes successfully."""
    with _replacing(path, "w", "utf-8") as stream:
        # tempfile's wrapper is not a TextIO by class, but in text mode it
        # delegates every attribute to the TextIOWrapper it holds.
        yield cast(TextIO, stream)


def write_private_bytes(path: str | Path, content: bytes) -> None:
    """Replace *path* atomically, flushed to disk first so a crash keeps the old or new file."""
    with _replacing(path, "wb") as stream:
        stream.write(content)
        stream.flush()
        os.fsync(stream.fileno())


@contextmanager
def reserve_export_paths(base: Path, *suffixes: str) -> Iterator[tuple[Path, ...]]:
    """Reserve matching owner-only names, rolling back just this export on failure.

    The caller replaces the empty placeholders with completed files. A collision
    on any suffix retries the entire group with the same numeric suffix.
    """
    if not suffixes or len({suffix.casefold() for suffix in suffixes}) != len(suffixes):
        raise ValueError("Expected distinct export suffixes")
    for index in count():
        stem = base.name if index == 0 else f"{base.name}-{index}"
        paths = tuple(base.with_name(stem + suffix) for suffix in suffixes)
        with ExitStack() as cleanup:
            try:
                for path in paths:
                    fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
                    cleanup.callback(path.unlink, missing_ok=True)
                    os.close(fd)
            except FileExistsError:
                continue
            yield paths
            cleanup.pop_all()
            return


class FileRevision(NamedTuple):
    device: int
    inode: int
    modified_ns: int
    size: int


def revision_from_stat(stat: os.stat_result) -> FileRevision:
    """Distinguish atomic replacements even when size and timestamp match."""
    return FileRevision(stat.st_dev, stat.st_ino, stat.st_mtime_ns, stat.st_size)


def file_revision(path: str | Path) -> FileRevision | None:
    """A missing file is distinct from a failed permission or I/O check."""
    try:
        return revision_from_stat(os.stat(path))
    except FileNotFoundError:
        return None


def regular_file_revision(path: str | Path) -> FileRevision | None:
    """Reject links and special files before reading, replacing or deleting them."""
    try:
        info = os.lstat(path)
    except FileNotFoundError:
        return None
    if not S_ISREG(info.st_mode):
        raise OSError("Private storage requires a regular file")
    return revision_from_stat(info)


def open_private_regular(path: str, flags: int) -> int:
    """Open a single-link regular file, tightening the opened inode on writes."""
    writing = bool(flags & (os.O_WRONLY | os.O_RDWR))
    # Defer truncation until the open file has been checked.
    fd = os.open(
        path, (flags & ~os.O_TRUNC) | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0), 0o600
    )
    try:
        info = os.fstat(fd)
        if not S_ISREG(info.st_mode) or info.st_nlink != 1:
            raise OSError("Private storage requires a single-link regular file")
        # Also validate the pathname on platforms lacking O_NOFOLLOW.
        named = os.lstat(path)
        if not S_ISREG(named.st_mode) or not os.path.samestat(named, info):
            raise OSError("Private file changed during open")
        if writing and hasattr(os, "fchmod"):
            os.fchmod(fd, 0o600)
        if flags & os.O_TRUNC:
            os.ftruncate(fd, 0)
        return fd
    except BaseException:
        os.close(fd)
        raise


def read_private_secret(path: str | Path, limit: int = 4096) -> bytes:
    """Read a small secret from a regular file and tighten legacy permissions."""
    with open(path, "rb", opener=open_private_regular) as stream:
        fd = stream.fileno()
        if hasattr(os, "fchmod") and os.fstat(fd).st_mode & 0o177:
            os.fchmod(fd, 0o600)
        value = stream.read(limit + 1)
    if not value or len(value) > limit:
        raise ValueError("Invalid secret file size")
    return value


@contextmanager
def open_private_sqlite(path: Path, *, read_only: bool = False) -> Iterator[sqlite3.Connection]:
    """Open an existing regular database and reject a replaced pathname before using it."""
    location = path.parent.resolve() / path.name
    uri = location.as_uri() + ("?mode=ro" if read_only else "?mode=rw")
    with open(location, "rb", opener=open_private_regular) as source:
        original = os.fstat(source.fileno())
        with closing(sqlite3.connect(uri, uri=True, timeout=30)) as db, db:
            current = location.lstat()
            if not S_ISREG(current.st_mode) or current.st_nlink != 1 or not os.path.samestat(original, current):
                raise OSError("Private database path changed during open")
            db.execute("PRAGMA trusted_schema = OFF")
            db.execute("PRAGMA foreign_keys = ON")
            yield db

def _unique_object(pairs: list[tuple[str, Any]]) -> dict:
    obj = {}
    for key, value in pairs:
        if key in obj:
            raise ValueError("Duplicate JSON key")
        obj[key] = value
    return obj


def _finite_number(token: str) -> float:
    value = float(token)
    if not math.isfinite(value):
        raise ValueError("JSON numbers must be finite")
    return value


class RevisionConflict(OSError):
    """The target no longer matches the version used to prepare a change."""


def read_private_json(path: str | Path, *, strict: bool = False) -> tuple[object, FileRevision]:
    """Pair decoded JSON with the stable revision of the opened file."""
    with open(path, encoding="utf-8-sig") as stream:
        revision = revision_from_stat(os.fstat(stream.fileno()))
        try:
            if strict:
                data = json.load(
                    stream, object_pairs_hook=_unique_object,
                    parse_constant=_finite_number, parse_float=_finite_number,
                )
            else:
                data = json.load(stream)
        except RecursionError as exc:
            if not strict:
                raise
            raise ValueError("JSON is nested too deeply") from exc
        if revision != revision_from_stat(os.fstat(stream.fileno())):
            raise RevisionConflict("JSON file changed during read")
        return data, revision


def write_private_json(
    path: str | Path, data: object, *, expected: FileRevision | None | Literal[False] = False
) -> FileRevision:
    """Require a matching revision before replacement. None requires absence, False skips the check."""
    with private_file_writer(path) as stream:
        json.dump(data, stream, indent=2, ensure_ascii=False, allow_nan=False)
        stream.flush()
        revision = revision_from_stat(os.fstat(stream.fileno()))
        if expected is not False and regular_file_revision(path) != expected:
            raise RevisionConflict("JSON file changed during write")
    return revision


def chmod_quietly(path: str | Path, mode: int = 0o600) -> None:
    """Best-effort chmod: some filesystems (FAT/NTFS mounts, Windows) refuse it."""
    with suppress(OSError):
        os.chmod(path, mode)


def create_owner_only(path: str | Path) -> None:
    """Create *path* owner-only (0o600) if it is missing; an existing file is kept."""
    with suppress(OSError):  # unsupported filesystem / Windows
        os.close(os.open(path, os.O_CREAT | os.O_WRONLY | os.O_APPEND, 0o600))


def ensure_private_file(path: str | Path) -> None:
    """Replace the destination with an empty owner-only file."""
    with private_file_writer(path):
        pass
