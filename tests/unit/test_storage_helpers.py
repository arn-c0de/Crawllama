"""Shared helpers for durable private files and optimistic Redis transactions."""
import os
from stat import S_IMODE

import pytest

from utils.private_files import write_private_bytes
from utils.redis_utils import watched_transaction


def test_private_bytes_are_synced_and_owner_only(tmp_path, monkeypatch):
    path = tmp_path / "secret"
    synced = []
    fsync = os.fsync
    monkeypatch.setattr(os, "fsync", lambda fd: synced.append(path.exists()) or fsync(fd))

    write_private_bytes(path, b"\x00\xff\n")

    assert path.read_bytes() == b"\x00\xff\n"
    assert synced == [False]  # synced before the file was published
    if os.name == "posix":
        assert S_IMODE(path.stat().st_mode) == 0o600


def test_failed_sync_keeps_previous_bytes(tmp_path, monkeypatch):
    path = tmp_path / "secret"
    path.write_bytes(b"old")

    def fail(fd):
        raise OSError("disk full")

    monkeypatch.setattr(os, "fsync", fail)
    with pytest.raises(OSError, match="disk full"):
        write_private_bytes(path, b"new")
    assert path.read_bytes() == b"old"
    assert list(tmp_path.iterdir()) == [path]


def test_watched_transaction_retries_after_a_conflict(fake_redis):
    fake_redis.set("counter", 1)
    attempts = []

    def increment(pipe):
        value = int(pipe.get("counter"))
        attempts.append(value)
        if len(attempts) == 1:
            fake_redis.set("counter", 10)  # another client wins the race
        pipe.multi()
        pipe.set("counter", value + 1)
        pipe.execute()
        return value + 1

    assert watched_transaction(fake_redis, ["counter"], increment, "conflict") == 11
    assert attempts == [1, 10]
    assert int(fake_redis.get("counter")) == 11


def test_watched_transaction_reports_persistent_conflicts(fake_redis):
    attempts = []

    def always_conflict(pipe):
        attempts.append(1)
        fake_redis.incr("counter")
        pipe.multi()
        pipe.set("other", "x")
        pipe.execute()

    with pytest.raises(RuntimeError, match="keys changed"):
        watched_transaction(fake_redis, ["counter"], always_conflict, "keys changed")
    assert len(attempts) == 5
    assert fake_redis.get("other") is None


def test_watched_transaction_passes_on_other_errors(fake_redis):
    def reject(pipe):
        raise ValueError("limit reached")

    with pytest.raises(ValueError, match="limit reached"):
        watched_transaction(fake_redis, ["counter"], reject, "conflict")
