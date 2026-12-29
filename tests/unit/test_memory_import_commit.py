"""Imports are staged until the entire memory file has been persisted."""

import json
from copy import deepcopy
from unittest.mock import Mock

import pytest

from core.memory.store import MemoryStore


@pytest.fixture
def store(tmp_path):
    memory = MemoryStore(memory_file=str(tmp_path / "memory.json"))
    assert memory.add_note("existing")
    return memory


@pytest.mark.parametrize("merge", [True, False])
def test_failed_write_preserves_original_memory_and_disk(store, tmp_path, merge, monkeypatch):
    imported = tmp_path / "import.json"
    imported.write_text(json.dumps({"notes": [{"text": "new"}]}))
    original = store.data
    before = deepcopy(original)
    saved = (tmp_path / "memory.json").read_bytes()
    write = Mock(side_effect=OSError("disk full"))
    monkeypatch.setattr(store, "_write_data", write)

    assert store.import_from_json(str(imported), merge=merge) is False
    write.assert_called_once()
    assert store.data is original and store.data == before
    assert (tmp_path / "memory.json").read_bytes() == saved


@pytest.mark.parametrize("raw", [
    "{", "null", "[]", "{}", '{"unknown": []}', '{"notes": "wrong"}',
    '{"notes": [null]}', '{"notes": [{"value": "missing text"}]}',
    '{"notes": [{"text": "  "}]}', '{"domains": [{"value": []}]}',
    '{"notes": [{"text": "note", "metadata": 42}]}',
])
def test_invalid_replacement_never_commits(store, tmp_path, raw, monkeypatch):
    imported = tmp_path / "import.json"
    imported.write_text(raw)
    commit = Mock()
    monkeypatch.setattr(store, "_commit_data", commit)
    assert store.import_from_json(str(imported), merge=False) is False
    commit.assert_not_called()
    assert store.data["notes"][0]["text"] == "existing"


def test_invalid_later_category_leaves_earlier_merge_untouched(store, tmp_path):
    imported = tmp_path / "import.json"
    imported.write_text(json.dumps({"domains": [{"value": "example.org"}], "notes": [{"text": []}]}))
    before = deepcopy(store.data)
    assert store.import_from_json(str(imported)) is False
    assert store.data == before


def test_merge_keeps_first_entry_and_replacement_fills_absent_categories(store, tmp_path):
    imported = tmp_path / "import.json"
    imported.write_text(json.dumps({
        "notes": [{"text": "existing"}, {"text": "second"}, {"text": "second", "category": "duplicate"}],
        "domains": [{"value": "example.org"}, {"value": "example.org"}],
    }))
    assert store.import_from_json(str(imported))
    assert [entry["text"] for entry in store.data["notes"]] == ["existing", "second"]
    assert store.data["notes"][1] == {"text": "second"}
    assert store.data["domains"] == [{"value": "example.org"}]
    imported.write_text('{"domains": []}')
    assert store.import_from_json(str(imported), merge=False)
    assert store.data["domains"] == store.data["notes"] == []
    assert MemoryStore(store.memory_file).data == store.data
