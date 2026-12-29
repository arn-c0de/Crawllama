"""Aligned document batches must be validated before any index writes."""

from unittest.mock import Mock, call

import pytest


@pytest.fixture
def manager():
    from tools.rag import RAGManager

    rag = RAGManager.__new__(RAGManager)
    rag.fallback_mode = False
    rag.collection = Mock()
    rag.batch_size = 2
    return rag


@pytest.mark.parametrize("field", ["ids", "metadatas"])
@pytest.mark.parametrize("count", [0, 2, 4])
@pytest.mark.parametrize("use_batch", [True, False])
def test_mismatched_lists_fail_before_any_write(manager, field, count, use_batch):
    values = [str(n) if field == "ids" else {"n": n} for n in range(count)]
    assert manager.add_documents(["one", "two", "three"], use_batch=use_batch, **{field: values}) is False
    manager.collection.add.assert_not_called()


def test_deduplication_across_batches_keeps_first_metadata(manager):
    metadata = [{"row": n} for n in range(4)]
    assert manager.add_documents(["a", "b", "dup", "c"], metadata, ["1", "2", "1", "3"]) is True
    assert manager.collection.add.call_args_list == [
        call(documents=["a", "b"], metadatas=metadata[:2], ids=["1", "2"]),
        call(documents=["c"], metadatas=[metadata[3]], ids=["3"]),
    ]


def test_generated_ids_and_default_metadata_in_one_write(manager, monkeypatch):
    monkeypatch.setattr("tools.rag.hmac_sha256_hex", lambda text: f"id-{text}")
    assert manager.add_documents(["a", "b", "a", "c"], use_batch=False) is True
    manager.collection.add.assert_called_once_with(
        documents=["a", "b", "c"], metadatas=[{"source": "unknown"}] * 3, ids=["id-a", "id-b", "id-c"]
    )


@pytest.mark.parametrize("size", [0, -1])
def test_invalid_batch_size_cannot_signal_success(manager, size):
    manager.batch_size = size
    assert manager.add_documents(["a"], ids=["1"]) is False
    manager.collection.add.assert_not_called()


@pytest.mark.parametrize(("field", "last"), [
    ("texts", None), ("texts", "   "), ("ids", ""), ("ids", 7),
    ("metadatas", "private detail"), ("metadatas", {1: "not a field name"}),
])
def test_invalid_last_row_prevents_earlier_writes(manager, field, last):
    rows = {
        "texts": ["first", "second", "third"],
        "ids": ["1", "2", "3"],
        "metadatas": [{"source": "local"} for _ in range(3)],
    }
    rows[field][-1] = last
    assert not manager.add_documents(**rows)
    manager.collection.add.assert_not_called()


def test_index_write_error_never_logs_document_text(manager, caplog):
    manager.collection.add.side_effect = ValueError("private document text")
    assert not manager.add_documents(["private document text"], ids=["a"])
    assert "private document text" not in caplog.text
