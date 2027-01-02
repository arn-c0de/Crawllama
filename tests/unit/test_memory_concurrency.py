"""Concurrent mutations must preserve quotas and the committed snapshot."""

from concurrent.futures import ThreadPoolExecutor
from threading import Barrier

import pytest

from core.memory.store import MemoryStore
from utils.private_files import reserve_export_paths


def test_parallel_notes_commit_all_successful_writes(tmp_path):
    store = MemoryStore(str(tmp_path / "memory.json"))
    with ThreadPoolExecutor(max_workers=6) as pool:
        assert all(pool.map(store.add_note, map(str, range(30))))
    assert {row["text"] for row in store.get_all_notes()} == set(map(str, range(30)))
    assert store.data == MemoryStore(store.memory_file).data


def test_quota_check_and_note_write_are_one_operation(tmp_path):
    store = MemoryStore(str(tmp_path / "memory.json"), per_user_limit=3)

    def append(number):
        try:
            return store.add_note(str(number))
        except ValueError as exc:
            if "quota" not in str(exc):
                raise
            return False

    with ThreadPoolExecutor(max_workers=8) as pool:
        assert sum(pool.map(append, range(24))) == 3
    assert len(MemoryStore(store.memory_file).get_all_notes()) == 3


def test_stores_sharing_one_revision_cannot_both_win(tmp_path):
    path = str(tmp_path / "memory.json")
    stores = [MemoryStore(path), MemoryStore(path)]
    start = Barrier(2, timeout=5)

    def write(index):
        start.wait()
        return stores[index].add_note(str(index))

    with ThreadPoolExecutor(max_workers=2) as pool:
        outcomes = list(pool.map(write, [0, 1]))
    assert sum(outcomes) == 1
    winner = outcomes.index(True)
    assert MemoryStore(path).get_all_notes()[0]["text"] == str(winner)
    other = stores[1 - winner]
    other.refresh_if_changed()
    assert other.add_note("after refresh")
    assert len(MemoryStore(path).get_all_notes()) == 2


def test_concurrent_first_open_publishes_one_revision(tmp_path):
    path = str(tmp_path / "memory.json")
    with ThreadPoolExecutor(max_workers=6) as pool:
        stores = list(pool.map(MemoryStore, [path] * 12))
    assert len({store._file_revision for store in stores}) == 1
    assert stores[0]._file_revision is not None


def test_getters_and_search_are_detached_from_store(tmp_path):
    store = MemoryStore(str(tmp_path / "memory.json"))
    assert store.add_note("text", metadata={"items": [1]})
    for snapshot in (store.get_all()["notes"], store.get_all_notes(), store.search("text")["notes"]):
        snapshot[0]["metadata"]["items"].append(2)
        snapshot.clear()
    assert store.get_all_notes()[0]["metadata"] == {"items": [1]}
    assert store.data == MemoryStore(store.memory_file).data


@pytest.mark.parametrize("suffixes", [(), (".json", ".json"), (".txt", ".TXT")])
def test_ambiguous_reservations_fail_before_creating_files(tmp_path, suffixes):
    with pytest.raises(ValueError), reserve_export_paths(tmp_path / "file", *suffixes):
        pytest.fail("Ambiguous reservations should not be published")
    assert not list(tmp_path.iterdir())
