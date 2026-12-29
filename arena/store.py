"""Atomic, immutable run storage (plan §21).

Layout::

    data/arena/runs/<run_id>/
      manifest.json
      results.jsonl
      events.jsonl
      summary.json
      COMPLETE          # marker written last
    data/arena/index.jsonl

A writer prepares a private staging directory and writes the COMPLETE marker
last. A single rename publishes the run. Publication, index updates, baseline
changes and retention share the same interprocess lock.

Permissions: run directories are ``0o700`` and files ``0o600`` — arena outputs
may contain OSINT/PII, matching the existing owner-only ``data/`` subdirs.
"""

from __future__ import annotations

import os
import shutil
import tempfile
from collections.abc import Iterable, Iterator
from contextlib import ExitStack, contextmanager
from pathlib import Path
from typing import TextIO, TypeVar

from filelock import FileLock
from pydantic import BaseModel

from arena.schema import Event, RunManifest, RunResult, RunSummary
from utils.private_files import private_file_writer

DEFAULT_ARENA_ROOT = Path("data/arena")
_DIR_MODE = 0o700
_FILE_MODE = 0o600
COMPLETE_MARKER = "COMPLETE"

_M = TypeVar("_M", bound=BaseModel)


def secure_mkdir(path: Path) -> None:
    path.mkdir(parents=True, exist_ok=True)
    try:
        os.chmod(path, _DIR_MODE)
    except OSError:
        pass


@contextmanager
def atomic_writer(path: Path) -> Iterator[TextIO]:
    """Publish a complete file with owner-only permissions after flushing to disk."""
    with private_file_writer(path) as stream:
        yield stream
        stream.flush()
        os.fsync(stream.fileno())
    _fsync_dir(path.parent)


def write_secure(path: Path, text: str, *, flags: int = os.O_TRUNC) -> None:
    """Replace atomically, append, or create exclusively. The caller serializes appends."""
    if flags == os.O_TRUNC:
        with atomic_writer(path) as stream:
            stream.write(text)
        return
    if flags not in (os.O_APPEND, os.O_EXCL):
        raise ValueError("Unsupported write mode")
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | flags | getattr(os, "O_NOFOLLOW", 0), _FILE_MODE)
    with os.fdopen(fd, "w", encoding="utf-8") as fh:
        fh.write(text)
        fh.flush()
        os.fsync(fh.fileno())


def write_jsonl(path: Path, models: Iterable[BaseModel]) -> None:
    """Serialize one row at a time, keeping the previous file on failure."""
    with atomic_writer(path) as stream:
        for model in models:
            stream.write(model.model_dump_json() + "\n")


def jsonl(models: Iterable[BaseModel]) -> str:
    """One compact JSON document per line."""
    return "".join(m.model_dump_json() + "\n" for m in models)


def iter_jsonl(path: Path, model: type[_M]) -> Iterator[_M]:
    """Validate every non-blank line of a JSON Lines file as *model*."""
    with path.open("rb") as stream:
        yield from _parse_rows(stream, path, model)


def _parse_rows(lines: Iterable[bytes], path: Path, model: type[_M]) -> Iterator[_M]:
    for number, line in enumerate(lines, 1):
        if line.strip():
            try:
                yield model.model_validate_json(line)
            except ValueError:
                raise ValueError(f"Invalid record in {path.name} at line {number}") from None


def plain_run_id(run_id: str) -> bool:
    """Run ids occupy exactly one directory component."""
    return (
        isinstance(run_id, str) and bool(run_id.strip()) and run_id not in (".", "..")
        and "/" not in run_id and "\\" not in run_id and "\x00" not in run_id
        and Path(run_id).name == run_id
    )


def _fsync_dir(path: Path) -> None:
    try:
        dfd = os.open(path, os.O_RDONLY)
        try:
            os.fsync(dfd)
        finally:
            os.close(dfd)
    except OSError:
        pass


class ArenaStore:
    """Reads and writes immutable run directories under an arena root."""

    def __init__(self, root: str | os.PathLike[str] = DEFAULT_ARENA_ROOT) -> None:
        self.root = Path(root)
        self.runs_dir = self.root / "runs"
        self.index_path = self.root / "index.jsonl"
        self._lock = FileLock(str(self.index_path) + ".lock", mode=0o600)

    @contextmanager
    def mutation(self) -> Iterator[None]:
        """Serialize read-modify-write cycles, including nested index rebuilds."""
        secure_mkdir(self.root)
        with self._lock:
            if self.runs_dir.is_symlink():
                raise ValueError("Invalid run directory")
            yield

    # ------------------------------------------------------------------ #
    # Writing                                                            #
    # ------------------------------------------------------------------ #
    def write_run(
        self,
        manifest: RunManifest,
        results: list[RunResult],
        summary: RunSummary,
        events: list[Event] | None = None,
    ) -> Path:
        """Atomically persist a complete run; returns the final run directory."""
        run_id = manifest.run_id
        if not plain_run_id(run_id) or run_id.endswith(".partial"):
            raise ValueError("Invalid run id")
        if summary.run_id != run_id or any(row.run_id != run_id for row in results):
            raise ValueError("Mismatched run ids")
        if summary.scenario_count != len(results):
            raise ValueError("Summary count differs from result count")

        final_dir = self.runs_dir / run_id
        with self.mutation():
            secure_mkdir(self.runs_dir)
            if final_dir.exists() or final_dir.is_symlink():
                raise FileExistsError(final_dir)
            staging = Path(tempfile.mkdtemp(dir=self.runs_dir, suffix=".partial"))
            try:
                write_secure(staging / "manifest.json", manifest.model_dump_json(indent=2))
                write_jsonl(staging / "results.jsonl", results)
                write_jsonl(staging / "events.jsonl", events or ())
                write_secure(staging / "summary.json", summary.model_dump_json(indent=2))
                write_secure(staging / COMPLETE_MARKER, "")
                staging.rename(final_dir)
            except BaseException:
                if staging.exists():
                    rmtree(staging)
                raise
            _fsync_dir(self.runs_dir)
            self._append_index(summary)
        return final_dir

    def _append_index(self, summary: RunSummary) -> None:
        """Append under the mutation lock. A completed run can always be reindexed."""
        if self.index_path.is_symlink():
            raise ValueError("Invalid index path")
        previous_size = self.index_path.stat().st_size if self.index_path.exists() else 0
        try:
            write_secure(self.index_path, summary.model_dump_json() + "\n", flags=os.O_APPEND)
        except BaseException:
            if self.index_path.is_file():
                os.truncate(self.index_path, previous_size)
            raise
        _fsync_dir(self.root)

    def is_complete(self, run_id: str) -> bool:
        if self.runs_dir.is_symlink() or not plain_run_id(run_id) or run_id.endswith(".partial"):
            return False
        path = self.runs_dir / run_id
        return not path.is_symlink() and (path / COMPLETE_MARKER).is_file()

    def require_complete(self, run_id: str) -> None:
        """Raise ValueError unless *run_id* names a completed run."""
        if not self.is_complete(run_id):
            raise ValueError(f"run {run_id!r} not found or incomplete")

    def list_runs(self) -> list[str]:
        """Sorted run ids for completed runs only (ignores *.partial)."""
        if self.runs_dir.is_symlink() or not self.runs_dir.exists():
            return []
        return sorted(p.name for p in self.runs_dir.iterdir() if self.is_complete(p.name))

    def read_manifest(self, run_id: str) -> RunManifest:
        self.require_complete(run_id)
        return RunManifest.model_validate_json((self.runs_dir / run_id / "manifest.json").read_bytes())

    def read_summary(self, run_id: str) -> RunSummary:
        self.require_complete(run_id)
        return RunSummary.model_validate_json((self.runs_dir / run_id / "summary.json").read_bytes())

    def read_results(self, run_id: str) -> list[RunResult]:
        self.require_complete(run_id)
        return list(iter_jsonl(self.runs_dir / run_id / "results.jsonl", RunResult))

    def read_run(self, run_id: str) -> tuple[RunManifest, list[RunResult]]:
        """Manifest and results of one run."""
        return self.read_manifest(run_id), self.read_results(run_id)

    def iter_index(self) -> Iterator[RunSummary]:
        if not self.index_path.exists():
            return
        # Capture an open file and its byte boundary together. A rebuild
        # publishes another inode and later appends stay outside this view.
        with ExitStack() as files:
            with self._lock:
                try:
                    stream = files.enter_context(self.index_path.open("rb"))
                except FileNotFoundError:
                    return
                end = os.fstat(stream.fileno()).st_size

            def lines() -> Iterator[bytes]:
                remaining = end
                while remaining:
                    line = stream.readline(remaining)
                    if not line:
                        break
                    remaining -= len(line)
                    yield line

            yield from _parse_rows(lines(), self.index_path, RunSummary)

    def find_incomplete(self) -> list[str]:
        """Partial/abandoned run directories (for ``arena doctor``)."""
        if self.runs_dir.is_symlink() or not self.runs_dir.exists():
            return []
        return sorted(
            p.name
            for p in self.runs_dir.iterdir()
            if p.is_dir() and not p.is_symlink() and not self.is_complete(p.name)
        )


def rmtree(path: Path) -> None:
    """Remove owned artifacts without descending through directory symlinks."""
    if path.is_symlink():
        path.unlink()
    else:
        shutil.rmtree(path)


# Underscore names from before these helpers became the package-wide API.
_secure_mkdir = secure_mkdir
_write_secure = write_secure
_jsonl = jsonl
_iter_jsonl = iter_jsonl
_rmtree = rmtree
