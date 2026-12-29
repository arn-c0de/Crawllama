"""Cache manager for web content and search results."""
import asyncio
import contextlib
import hashlib
import json
import logging
import os
from collections import OrderedDict
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

from core import telemetry
from utils.private_files import private_file_writer
from utils.units import BYTES_PER_MB

logger = logging.getLogger("crawllama")

# Maximum entries in the in-memory LRU cache
_MEM_LRU_MAX = 128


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
        self.max_size_bytes = max_size_mb * BYTES_PER_MB
        # In-memory LRU: key_hash -> (timestamp, content)
        self._mem_cache: OrderedDict[str, tuple[datetime, Any]] = OrderedDict()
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

    def _get_key(self, identifier: str) -> str:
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
        telemetry.emit("cache.lookup", **{"outcome": outcome, "tier": tier, "arena.key_digest": key_hash[:12]})

    def get(self, key: str) -> Any:
        """
        Retrieve value from cache if not expired.

        Checks in-memory LRU first, then falls back to disk.

        Args:
            key: Cache key (URL, query, etc.)

        Returns:
            Cached content or None if expired/not found
        """
        resolved, content, key_hash, cache_file = self._locate(key, emit_miss=True)
        if resolved:
            return content

        raw = self._read_entry(cache_file)
        return self._decode_entry(raw, cache_file, key_hash) if raw is not None else None

    @staticmethod
    def _read_entry(cache_file: Path) -> bytes | None:
        """Keep I/O failures separate from corrupt data, which can be discarded."""
        try:
            return cache_file.read_bytes()
        except FileNotFoundError:
            return None
        except OSError as e:
            logger.error(f"Cache read error: {e}")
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
        """All entry files currently on disk."""
        return self.cache_dir.glob("*.json")

    def _mem_lookup(self, key_hash: str) -> tuple[bool, Any]:
        """Return (found, content) from the in-memory LRU, dropping expired entries."""
        entry = self._mem_cache.get(key_hash)
        if entry is None:
            return False, None
        ts, content = entry
        if self._expired(ts):
            self._mem_cache.pop(key_hash, None)
            return False, None
        self._mem_cache.move_to_end(key_hash)
        self._touch(key_hash)
        logger.debug("Cache hit (memory)")
        self._emit_lookup("hit", "memory", key_hash)
        return True, content

    def _expired(self, timestamp: datetime) -> bool:
        # Legacy entries have local naive times. ISO timestamps with an explicit
        # offset need an aware clock on both disk and subsequent memory hits.
        return datetime.now(timestamp.tzinfo) - timestamp > self.ttl

    @staticmethod
    def _parse_entry(raw: bytes | str) -> tuple[datetime, Any] | None:
        try:
            data = json.loads(raw)
            return datetime.fromisoformat(data["timestamp"]), data["content"]
        except (KeyError, ValueError, TypeError, RecursionError):
            logger.warning("Ignoring corrupt cache entry")
            return None

    def _discard_entry(self, cache_file: Path) -> bool:
        self._mem_cache.pop(cache_file.stem, None)
        try:
            cache_file.unlink()
            return True
        except FileNotFoundError:
            return False
        except OSError as e:
            logger.warning("Cache cleanup failed: %s", e)
            return False

    def _decode_entry(self, raw: bytes | str, cache_file: Path, key_hash: str) -> Any:
        """Decode a disk entry: TTL check, LRU promotion, corrupt-file cleanup."""
        entry = self._parse_entry(raw)
        if entry is None or self._expired(entry[0]):
            self._discard_entry(cache_file)
            self._emit_lookup("corrupt" if entry is None else "expired", "disk", key_hash)
            return None

        cached_time, content = entry
        self._mem_cache_put(key_hash, cached_time, content)
        self._touch(key_hash)
        logger.debug("Cache hit (disk)")
        self._emit_lookup("hit", "disk", key_hash)
        return content

    def _touch(self, key_hash: str) -> None:
        """Mark a disk entry as recently used.

        Size eviction drops the oldest mtime first; without this, hits never
        refreshed it and the "LRU" evicted the most-used entries first (FIFO).
        The TTL is unaffected: it is read from the stored timestamp.
        """
        with contextlib.suppress(OSError):
            os.utime(self._entry_path(key_hash))

    @staticmethod
    def _serialize_entry(key: str, content: Any, now: datetime) -> str:
        """JSON text of a cache entry (raises TypeError/ValueError if not serializable)."""
        return json.dumps({"timestamp": now.isoformat(), "key": key, "content": content}, ensure_ascii=False, indent=2)

    @staticmethod
    def _write_payload(cache_file: Path, payload: str) -> None:
        with private_file_writer(cache_file) as stream:
            stream.write(payload)

    def _mem_cache_put(self, key_hash: str, timestamp: datetime, content: Any):
        """Add entry to in-memory LRU, evicting oldest if at capacity."""
        self._mem_cache[key_hash] = (timestamp, content)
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
        key_hash = self._get_key(key)
        cache_file = self._entry_path(key_hash)
        now = datetime.now()

        try:
            payload = self._serialize_entry(key, content, now)
            # Atomic write (tmp + rename): a crash mid-write cannot leave a
            # truncated cache entry behind.
            self._write_payload(cache_file, payload)
        except (TypeError, ValueError, OSError) as e:
            logger.error(f"Cache write error: {e}")
            return

        self._mem_cache_put(key_hash, now, content)
        logger.debug("Cached")
        self._enforce_cache_limit()

    def _enforce_cache_limit(self) -> None:
        """
        Enforce cache size limit using LRU (Least Recently Used) eviction.

        Deletes oldest cache files if total size exceeds max_size_bytes.
        Uses a single stat() pass to avoid redundant filesystem calls.
        """
        # Single stat() pass: collect (path, size, mtime) tuples
        file_info = []
        total_size = 0
        for f in self._entry_files():
            try:
                st = f.stat()
                file_info.append((f, st.st_size, st.st_mtime))
                total_size += st.st_size
            except OSError:
                continue

        if total_size <= self.max_size_bytes:
            return  # Within limit, nothing to do

        # Sort by modification time (oldest first)
        file_info.sort(key=lambda x: x[2])

        # Delete oldest files until we're under the limit
        freed_bytes = 0
        deleted_count = 0
        for cache_file, file_size, _ in file_info:
            if total_size <= self.max_size_bytes:
                break

            try:
                cache_file.unlink()
                # Evict from memory LRU too
                key_hash = cache_file.stem
                self._mem_cache.pop(key_hash, None)
            except OSError:
                continue
            total_size -= file_size
            freed_bytes += file_size
            deleted_count += 1

        if deleted_count > 0:
            logger.info(
                f"Cache limit enforcement: deleted {deleted_count} old entries "
                f"(freed {freed_bytes / BYTES_PER_MB:.2f} MB)"
            )

    def clear(self) -> int:
        """
        Clear all cache files and in-memory LRU.

        Returns:
            Number of files deleted
        """
        count = 0
        for cache_file in self._entry_files():
            cache_file.unlink(missing_ok=True)
            count += 1

        self._mem_cache.clear()
        logger.info(f"Cache cleared: {count} files deleted")
        return count

    def clear_expired(self) -> int:
        """
        Remove expired and corrupt entries from disk and memory.

        Returns:
            Number of files deleted
        """
        count = 0
        for cache_file in self._entry_files():
            raw = self._read_entry(cache_file)
            if raw is None:
                continue
            entry = self._parse_entry(raw)
            if entry is None or self._expired(entry[0]):
                count += int(self._discard_entry(cache_file))

        logger.info(f"Expired cache cleared: {count} files deleted")
        return count

    def get_stats(self) -> dict[str, Any]:
        """
        Get cache statistics.

        Returns:
            Dictionary with cache stats
        """
        sizes = []
        for f in self._entry_files():
            try:
                sizes.append(f.stat().st_size)
            except FileNotFoundError:
                continue  # removed between glob() and stat()
        total_size = sum(sizes)

        return {
            "total_files": len(sizes),
            "total_size_bytes": total_size,
            "total_size_mb": round(total_size / BYTES_PER_MB, 2),
            "memory_entries": len(self._mem_cache),
            "memory_max": _MEM_LRU_MAX,
            "cache_dir": str(self.cache_dir)
        }

    async def async_get(self, key: str) -> Any:
        """
        Async version of get(), with the disk read offloaded to a thread.

        Checks in-memory LRU first, then falls back to disk.
        """
        resolved, content, key_hash, cache_file = self._locate(key, emit_miss=False)
        if resolved:
            return content
        raw = await asyncio.to_thread(self._read_entry, cache_file)
        return self._decode_entry(raw, cache_file, key_hash) if raw is not None else None

    async def async_set(self, key: str, content: Any) -> None:
        """
        Async version of set() with the disk write offloaded to a thread.

        Writes atomically like set(), so a concurrent reader never sees a
        half-written entry (which it would delete as corrupt).
        """
        key_hash = self._get_key(key)
        cache_file = self._entry_path(key_hash)
        now = datetime.now()
        try:
            payload = self._serialize_entry(key, content, now)
            await asyncio.to_thread(self._write_payload, cache_file, payload)
        except (TypeError, ValueError, OSError) as e:
            logger.error(f"Cache write error: {e}")
            return

        # Populate in-memory LRU
        self._mem_cache_put(key_hash, now, content)

        # Enforce disk size limit (sync — acceptable since eviction is rare)
        self._enforce_cache_limit()
