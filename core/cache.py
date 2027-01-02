"""Cache manager for web content and search results."""
import asyncio
import hashlib
import json
import logging
import os
import re
import stat
import time
from collections import OrderedDict
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, NamedTuple

from core import telemetry
from utils.private_files import FileRevision, path_lock, private_file_writer, revision_from_stat
from utils.units import BYTES_PER_MB

logger = logging.getLogger("crawllama")

# Maximum entries in the in-memory LRU cache
_MEM_LRU_MAX = 128
# A full directory scan is due after this time or after writing this share of
# the quota, which bounds what other processes can add unnoticed.
_SCAN_INTERVAL_SECONDS = 60.0
_SCAN_WRITE_SHARE = 0.05
# Evict below the limit so that a full cache does not scan on every write
_EVICTION_TARGET = 0.9
_ENTRY_NAME = re.compile(r"[0-9a-f]{64}\.json")


def _regular_revision(path: Path) -> FileRevision | None:
    try:
        info = path.lstat()
    except OSError:
        return None
    if not stat.S_ISREG(info.st_mode):
        return None
    return revision_from_stat(info)


class _MemoryEntry(NamedTuple):
    timestamp: datetime
    value: str | int | float | bytes | None
    revision: FileRevision

    @classmethod
    def snapshot(cls, timestamp: datetime, content: Any, raw: bytes, revision: FileRevision):
        # Page text and other immutable scalars need no JSON decoding on hits.
        value = content if type(content) in (str, int, float, bool, type(None)) else raw
        return cls(timestamp, value, revision)

    def content(self) -> Any:
        if isinstance(self.value, bytes):
            return json.loads(self.value)["content"]
        return self.value


class CacheManager:
    """Manages caching of web content with TTL and size limits.

    Uses a two-tier strategy: an in-memory LRU for hot entries and
    filesystem-backed JSON files for persistence.
    """

    def __init__(self, cache_dir: str = "data/cache", ttl_hours: int = 24, max_size_mb: int = 500):
        """
        Initialize cache manager with size limits.

        Args:
            cache_dir: Directory to store cache files
            ttl_hours: Time-to-live in hours
            max_size_mb: Maximum cache size in megabytes (default: 500MB)
        """
        self.cache_dir = Path(cache_dir)
        self.cache_dir.mkdir(parents=True, exist_ok=True)
        self.ttl = timedelta(hours=ttl_hours)
        self.max_size_bytes = max(0, int(max_size_mb * BYTES_PER_MB))
        # Keep disk updates and LRU changes together across worker threads.
        self._lock = path_lock(self.cache_dir)
        # Keep immutable JSON snapshots so callers cannot mutate subsequent hits.
        self._mem_cache: OrderedDict[str, _MemoryEntry] = OrderedDict()
        # Upper estimate of the disk usage since the last scan (None: not scanned)
        self._disk_usage: int | None = None
        self._written_since_scan = 0
        self._scanned_at = 0.0
        logger.info(f"Cache initialized: {self.cache_dir} (TTL: {ttl_hours}h, Max size: {max_size_mb}MB)")

    @classmethod
    def from_config(cls, config: dict) -> "CacheManager":
        """Build the cache from config.json settings (paths.cache_dir, cache.*)."""
        cache_config = config.get("cache", {})
        return cls(
            cache_dir=config.get("paths", {}).get("cache_dir", "data/cache"),
            ttl_hours=cache_config.get("ttl_hours", 24),
            max_size_mb=cache_config.get("max_size_mb", 500),
        )

    @staticmethod
    def _get_key(identifier: str) -> str:
        """
        Generate hash key for cache file.

        Args:
            identifier: Unique identifier (URL, query, etc.)

        Returns:
            SHA-256 hash of identifier
        """
        return hashlib.sha256(identifier.encode("utf-8")).hexdigest()

    def _entry_path(self, key_hash: str) -> Path:
        """Disk file of the entry with this key hash."""
        return self.cache_dir / f"{key_hash}.json"

    @staticmethod
    def _emit_lookup(outcome: str, tier: str, key_hash: str) -> None:
        attributes: dict[str, Any] = {"outcome": outcome, "tier": tier, "arena.key_digest": key_hash[:12]}
        telemetry.emit("cache.lookup", **attributes)

    def get(self, key: str) -> Any:
        """
        Retrieve value from cache if not expired.

        Checks in-memory LRU first, then falls back to disk.

        Args:
            key: Cache key (URL, query, etc.)

        Returns:
            Cached content or None if expired/not found
        """
        return self._get(key, emit_miss=True)

    def _get(self, key: str, *, emit_miss: bool) -> Any:
        with self._lock:
            resolved, content, key_hash, cache_file = self._locate(key, emit_miss=emit_miss)
            if resolved:
                return content

            snapshot = self._read_entry(cache_file)
            if snapshot is None:
                return None
            raw, revision = snapshot
            entry = self._parse_entry(raw, key_hash)
            if entry is None or self._expired(entry[0]):
                self._discard_entry(cache_file, revision)
                self._emit_lookup("corrupt" if entry is None else "expired", "disk", key_hash)
                return None

            timestamp, content = entry
            self._mem_cache_put(key_hash, _MemoryEntry.snapshot(timestamp, content, raw, revision), touch=True)
            self._emit_lookup("hit", "disk", key_hash)
            return content

    def _read_entry(self, cache_file: Path) -> tuple[bytes, FileRevision] | None:
        """Bound reads to the configured quota, including files grown after stat."""
        revision = _regular_revision(cache_file)
        if revision is None or revision.size > self.max_size_bytes:
            return None
        try:
            with cache_file.open("rb") as stream:
                raw = stream.read(revision.size + 1)
            if len(raw) != revision.size or _regular_revision(cache_file) != revision:
                return None
            return raw, revision
        except OSError as exc:
            logger.warning("Cache read failed (%s)", type(exc).__name__)
            return None

    def _locate(self, key: str, *, emit_miss: bool) -> tuple[bool, Any, str, Path]:
        """Answer a lookup without reading the disk where possible.

        Returns ``(resolved, content, key_hash, cache_file)``. *resolved* is True
        on a memory hit (content set) and when no disk entry exists (content
        None); otherwise the caller reads *cache_file*. Only the sync ``get``
        reports a disk miss to telemetry (*emit_miss*).
        """
        key_hash = self._get_key(key)
        cache_file = self._entry_path(key_hash)
        found, content = self._mem_lookup(key_hash)
        if found:
            return True, content, key_hash, cache_file
        if not cache_file.exists():
            logger.debug("Cache miss")
            if emit_miss:
                self._emit_lookup("miss", "disk", key_hash)
            return True, None, key_hash, cache_file
        return False, None, key_hash, cache_file

    def _entry_files(self):
        """Only files in the cache key namespace belong to this manager."""
        return (path for path in self.cache_dir.glob("*.json") if _ENTRY_NAME.fullmatch(path.name))

    def _mem_lookup(self, key_hash: str) -> tuple[bool, Any]:
        """Invalidate stale snapshots after another writer replaces or clears a key."""
        entry = self._mem_cache.get(key_hash)
        if entry is None:
            return False, None
        if self._expired(entry.timestamp) or _regular_revision(self._entry_path(key_hash)) != entry.revision:
            self._mem_cache.pop(key_hash, None)
            return False, None
        self._mem_cache_put(key_hash, entry, touch=True)
        self._emit_lookup("hit", "memory", key_hash)
        return True, entry.content()

    def _expired(self, timestamp: datetime) -> bool:
        # Legacy entries have local naive times. ISO timestamps with an explicit
        # offset need an aware clock on both disk and subsequent memory hits.
        return datetime.now(timestamp.tzinfo) - timestamp > self.ttl

    @staticmethod
    def _parse_entry(raw: bytes | str, key_hash: str) -> tuple[datetime, Any] | None:
        try:
            data = json.loads(raw)
            if "key" in data and (
                not isinstance(data["key"], str) or CacheManager._get_key(data["key"]) != key_hash
            ):
                return None
            return datetime.fromisoformat(data["timestamp"]), data["content"]
        except (KeyError, ValueError, TypeError, RecursionError):
            logger.warning("Ignoring corrupt cache entry")
            return None

    def _discard_entry(self, cache_file: Path, revision: FileRevision) -> bool:
        if _regular_revision(cache_file) != revision:
            return False
        self._mem_cache.pop(cache_file.stem, None)
        try:
            cache_file.unlink()
            return True
        except FileNotFoundError:
            return False
        except OSError as e:
            logger.warning("Cache cleanup failed: %s", e)
            return False

    def _touch(self, key_hash: str) -> None:
        """Refresh eviction age without changing the embedded expiration time."""
        try:
            os.utime(self._entry_path(key_hash), follow_symlinks=False)
        except (OSError, NotImplementedError):
            pass

    @staticmethod
    def _serialize_entry(key: str, content: Any, now: datetime) -> bytes:
        data = {"timestamp": now.isoformat(), "key": key, "content": content}
        return json.dumps(data, ensure_ascii=False, separators=(",", ":"), allow_nan=False).encode("utf-8")

    @staticmethod
    def _write_payload(cache_file: Path, payload: bytes) -> FileRevision:
        with private_file_writer(cache_file) as stream:
            stream.buffer.write(payload)
            stream.flush()
            info = os.fstat(stream.fileno())
            return revision_from_stat(info)

    def _mem_cache_put(self, key_hash: str, entry: _MemoryEntry, *, touch: bool = False):
        """Promote a validated snapshot, tracking our own mtime changes."""
        if touch:
            self._touch(key_hash)
            revision = _regular_revision(self._entry_path(key_hash))
            if revision is None or entry.revision._replace(modified_ns=revision.modified_ns) != revision:
                self._mem_cache.pop(key_hash, None)
                return
            entry = entry._replace(revision=revision)
        self._mem_cache[key_hash] = entry
        self._mem_cache.move_to_end(key_hash)
        while len(self._mem_cache) > _MEM_LRU_MAX:
            self._mem_cache.popitem(last=False)

    def set(self, key: str, content: Any) -> None:
        """
        Store value in cache with automatic size management.

        Args:
            key: Cache key
            content: Content to cache (must be JSON-serializable)
        """
        with self._lock:
            key_hash = self._get_key(key)
            cache_file = self._entry_path(key_hash)
            now = datetime.now()

            try:
                payload = self._serialize_entry(key, content, now)
                if len(payload) > self.max_size_bytes:
                    logger.debug("Skipping cache entry larger than the cache quota")
                    return
                revision = self._write_payload(cache_file, payload)
            except (TypeError, ValueError, RecursionError, OSError) as exc:
                logger.warning("Cache write failed (%s)", type(exc).__name__)
                return

            self._mem_cache_put(key_hash, _MemoryEntry.snapshot(now, content, payload, revision))
            logger.debug("Cached")
            if self._scan_due(len(payload)):
                self._enforce_cache_limit()

    def _inventory(self):
        for path in self._entry_files():
            revision = _regular_revision(path)
            if revision is not None:
                yield path, revision

    def _scan_due(self, written: int) -> bool:
        """Count a write and report whether the directory must be measured again.

        Replaced and deleted entries are not subtracted, so the estimate never
        falls below this manager's real usage.
        """
        if self._disk_usage is None:
            return True
        self._disk_usage += written
        self._written_since_scan += written
        return (
            self._disk_usage > self.max_size_bytes
            or self._written_since_scan > self.max_size_bytes * _SCAN_WRITE_SHARE
            or time.monotonic() - self._scanned_at >= _SCAN_INTERVAL_SECONDS
        )

    def _enforce_cache_limit(self) -> None:
        """Evict the least recently used files, skipping concurrent replacements."""
        entries = list(self._inventory())
        total = sum(revision.size for _, revision in entries)
        if total > self.max_size_bytes:
            target = self.max_size_bytes * _EVICTION_TARGET
            entries.sort(key=lambda item: item[1].modified_ns)
            # The newest entry only goes if the limit itself requires it.
            for index, (path, revision) in enumerate(entries):
                limit = self.max_size_bytes if index == len(entries) - 1 else target
                if total <= limit:
                    break
                if self._discard_entry(path, revision):
                    total -= revision.size
        self._disk_usage = total
        self._written_since_scan = 0
        self._scanned_at = time.monotonic()

    def clear(self) -> int:
        """
        Clear all cache files and in-memory LRU.

        Returns:
            Number of files deleted
        """
        with self._lock:
            count = sum(self._discard_entry(path, rev) for path, rev in self._inventory())
            self._mem_cache.clear()
            logger.info(f"Cache cleared: {count} files deleted")
            return count

    def clear_expired(self) -> int:
        """
        Remove expired and corrupt entries from disk and memory.

        Returns:
            Number of files deleted
        """
        with self._lock:
            count = 0
            for cache_file in self._entry_files():
                snapshot = self._read_entry(cache_file)
                if snapshot is None:
                    continue
                raw, revision = snapshot
                entry = self._parse_entry(raw, cache_file.stem)
                if entry is None or self._expired(entry[0]):
                    count += int(self._discard_entry(cache_file, revision))

            logger.info(f"Expired cache cleared: {count} files deleted")
            return count

    def get_stats(self) -> dict[str, Any]:
        """
        Get cache statistics.

        Returns:
            Dictionary with cache stats
        """
        with self._lock:
            total_files = total_size = 0
            for _, revision in self._inventory():
                total_size += revision.size
                total_files += 1

            return {
                "total_files": total_files,
                "total_size_bytes": total_size,
                "total_size_mb": round(total_size / BYTES_PER_MB, 2),
                "memory_entries": len(self._mem_cache),
                "memory_max": _MEM_LRU_MAX,
                "cache_dir": str(self.cache_dir)
            }

    async def async_get(self, key: str) -> Any:
        """Offload the entire lookup, including the mtime update on memory hits."""
        return await asyncio.to_thread(self._get, key, emit_miss=False)

    async def async_set(self, key: str, content: Any) -> None:
        """Offload the atomic write and the directory scan for size eviction."""
        await asyncio.to_thread(self.set, key, content)
