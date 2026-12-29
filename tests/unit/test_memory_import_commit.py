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


@pytest.mark.parametrize("merge", [True, False])
@pytest.mark.parametrize("limit", ["global", "user"])
def test_over_quota_import_cannot_write_partial_state(tmp_path, merge, limit):
    store = MemoryStore(str(tmp_path / "memory.json"),
                        per_user_limit=1 if limit == "user" else 10,
                        global_limit=1 if limit == "global" else 10)
    assert store.add_note("existing")
    before = (tmp_path / "memory.json").read_bytes()
    path = tmp_path / "import.json"
    notes = [{"text": "first"}]
    if not merge:
        notes.append({"text": "second"})
    path.write_text(json.dumps({"notes": notes, "domains": [{"value": "example.org"}]}))
    assert not store.import_from_json(str(path), merge=merge)
    assert store.get_all_domains() == []
    assert (tmp_path / "memory.json").read_bytes() == before


def test_legacy_rows_share_default_user_quota_and_duplicates_count_once(tmp_path):
    store = MemoryStore(str(tmp_path / "memory.json"), per_user_limit=1)
    path = tmp_path / "notes.json"
    path.write_text('{"notes":[{"text":"one"},{"text":"one"}]}')
    assert store.import_from_json(str(path))
    assert store.import_from_json(str(path))
    with pytest.raises(ValueError, match="quota exceeded"):
        store.add_note("two")
    assert store.add_note("two", user_id="other")
