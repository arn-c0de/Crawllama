"""Longitudinal / historical snapshots for a fixed target (plan §9).

Stores an immutable snapshot per (target, date) under
``data/arena/history/<target>/<YYYY-MM-DD>.json`` and builds a timeline. Drift
between consecutive snapshots is attributed with :mod:`arena.drift` (behaviour vs
acquisition vs confounded), holding the manifest to decide *why* the extraction
changed.
"""

from __future__ import annotations

import json
import os
import re
from datetime import date as calendar_date
from pathlib import Path
from typing import Any
from urllib.parse import quote

from filelock import FileLock

from arena.store import DEFAULT_ARENA_ROOT, secure_mkdir, write_secure

_SAFE = re.compile(r"[^A-Za-z0-9._-]")


def _safe_target(target: str) -> str:
    key = quote(target, safe="")
    if not target.strip() or key in (".", ".."):
        raise ValueError("Invalid snapshot target")
    return key


class HistoryStore:
    def __init__(self, root: str | os.PathLike[str] = DEFAULT_ARENA_ROOT) -> None:
        self.history_dir = Path(root) / "history"

    def _target_dir(self, target: str) -> Path:
        directory = self.history_dir / _safe_target(target)
        if self.history_dir.is_symlink() or directory.is_symlink():
            raise ValueError("Invalid snapshot directory")
        return directory

    def _directories(self, target: str) -> list[Path]:
        """Include pre-encoding directories, verifying ownership from each payload."""
        directory = self._target_dir(target)
        legacy = self.history_dir / _SAFE.sub("_", target)
        if legacy == directory or legacy.is_symlink():
            return [directory]
        return [legacy, directory]

    def write_snapshot(self, target: str, date: str, snapshot: dict[str, Any]) -> Path:
        """Write an immutable snapshot; refuses to overwrite an existing date."""
        if calendar_date.fromisoformat(date).isoformat() != date:
            raise ValueError("Expected YYYY-MM-DD")
        target_dir = self._target_dir(target)
        secure_mkdir(target_dir)
        path = target_dir / f"{date}.json"
        payload = {**snapshot, "target": target, "date": date}
        with FileLock(str(target_dir / ".snapshot.lock"), mode=0o600):
            directories = self._directories(target)
            previous = directories[0] / path.name
            if (previous != path and previous.is_file() and not previous.is_symlink()
                    and json.loads(previous.read_text(encoding="utf-8")).get("target") == target):
                raise FileExistsError(previous)
            if path.exists() or path.is_symlink():
                raise FileExistsError(f"snapshot already exists (immutable): {path}")
            write_secure(path, json.dumps(payload, indent=2, allow_nan=False))
        return path

    def timeline(self, target: str) -> list[dict[str, Any]]:
        """Return snapshots for a target, sorted by date ascending."""
        snapshots = {}
        for directory in self._directories(target):
            for path in directory.glob("*.json"):
                if path.is_file() and not path.is_symlink():
                    data = json.loads(path.read_text(encoding="utf-8"))
                    if data.get("target") == target:
                        snapshots[path.stem] = data
        return [snapshots[key] for key in sorted(snapshots)]

    def targets(self) -> list[str]:
        if not self.history_dir.exists() or self.history_dir.is_symlink():
            return []
        names = set()
        for directory in self.history_dir.iterdir():
            if directory.is_symlink() or not directory.is_dir():
                continue
            for path in directory.glob("*.json"):
                if path.is_file() and not path.is_symlink():
                    target = json.loads(path.read_text(encoding="utf-8")).get("target")
                    if isinstance(target, str) and directory in self._directories(target):
                        names.add(target)
        return sorted(names)
