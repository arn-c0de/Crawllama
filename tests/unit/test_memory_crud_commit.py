"""A failed write must never change the memory visible to later operations."""
from copy import deepcopy
from unittest.mock import Mock

import pytest

from core.memory.store import MemoryStore


@pytest.fixture
def store(tmp_path):
    return MemoryStore(str(tmp_path / "memory.json"))


@pytest.mark.parametrize(("method", "value"), [
    ("remember_email", "test@example.org"),
    ("remember_phone", "+49 12345678"),
    ("remember_ip", "192.0.2.1"),
    ("remember_username", "tester"),
    ("remember_domain", "example.org"),
    ("add_note", "new note"),
])
def test_failed_add_can_be_retried(store, monkeypatch, method, value):
    original = store.data
    snapshot = deepcopy(original)
    add = getattr(store, method)
    with monkeypatch.context() as patch:
        patch.setattr(store, "_write_data", Mock(side_effect=OSError("read-only")))
        assert add(value) is False
        assert store.data is original
        assert original == snapshot
    assert add(value) is True
    assert MemoryStore(store.memory_file).data == store.data


@pytest.mark.parametrize(("method", "args"), [
    ("forget_email", ("test@example.org",)),
    ("forget_note", ("keep this",)),
    ("clear_category", ("email",)),
    ("clear_all", ()),
    ("remember_email", ("Test@example.org", {"source": "new"})),
])
def test_failed_update_or_delete_cannot_leak_into_later_save(store, monkeypatch, method, args):
    assert store.remember_email("test@example.org", {"source": "old"})
    assert store.add_note("keep this")
    original = store.data
    snapshot = deepcopy(original)
    with monkeypatch.context() as patch:
        patch.setattr(store, "_write_data", Mock(side_effect=OSError("read-only")))
        assert getattr(store, method)(*args) is False
        assert store.data is original
        assert original == snapshot
    assert store.add_note("later")
    restored = MemoryStore(store.memory_file)
    assert restored.get_all_emails() == snapshot["emails"]
    assert restored.get_all_notes()[0] == snapshot["notes"][0]


def test_duplicate_email_merges_only_its_metadata_and_retains_duplicate_result(store):
    assert store.remember_email("first@example.org", {"source": "old", "keep": True})
    assert store.remember_email("second@example.org")
    original = store.data
    assert store.remember_email("FIRST@example.org", {"source": "new"}) is False
    assert store.data["notes"] is original["notes"]
    assert store.data["emails"][1] is original["emails"][1]
    assert original["emails"][0]["metadata"]["source"] == "old"
    assert store.data["emails"][0]["metadata"] == {"source": "new", "keep": True}
    assert MemoryStore(store.memory_file).data == store.data
