import json
import sqlite3
from contextlib import closing

from tools.rag import RAGManager, existing_document_count
from tools.rag_legacy import LEGACY_INDEX_NAME
from tools.vector_index import INDEX_NAME


def _old_index(path):
    with closing(sqlite3.connect(path)) as db, db:
        db.executescript("""
            CREATE TABLE databases(id, name, tenant_id);
            CREATE TABLE collections(id, name, database_id);
            CREATE TABLE segments(id, scope, collection);
            CREATE TABLE max_seq_id(segment_id, seq_id);
            CREATE TABLE embeddings(id, segment_id, embedding_id);
            CREATE TABLE embedding_metadata(id, key, string_value, int_value, float_value, bool_value);
            CREATE TABLE embedding_metadata_array(id, key, string_value, int_value, float_value, bool_value);
            CREATE TABLE embeddings_queue(seq_id, operation, topic, id, metadata);
            INSERT INTO databases VALUES ('db', 'default_database', 'default_tenant');
            INSERT INTO collections VALUES ('collection', 'web_documents', 'db');
            INSERT INTO segments VALUES ('segment', 'METADATA', 'collection');
            INSERT INTO max_seq_id VALUES ('segment', 10);
            INSERT INTO embeddings VALUES (1, 'segment', 'doc'), (2, 'segment', 'old');
            INSERT INTO embedding_metadata VALUES
                (1, 'chroma:document', 'Stored document', NULL, NULL, NULL),
                (1, 'source', 'fixture', NULL, NULL, NULL),
                (1, 'visible', NULL, NULL, NULL, 0),
                (2, 'chroma:document', 'Deleted document', NULL, NULL, NULL);
            INSERT INTO embedding_metadata_array VALUES (1, 'tags', 'reference', NULL, NULL, NULL);
        """)
        db.executemany("INSERT INTO embeddings_queue VALUES (?, ?, 'persistent://default/default/collection', ?, ?)", [
            (8, 3, "doc", None),  # already reflected in the legacy metadata snapshot
            (11, 1, "doc", json.dumps({"source": "updated"})),
            (12, 3, "old", None),
            (13, 2, "recent", json.dumps({"chroma:document": "Recent document", "source": "updated"})),
        ])


def test_migration_preserves_documents_metadata_ids_and_unapplied_changes(tmp_path):
    legacy = tmp_path / LEGACY_INDEX_NAME
    _old_index(legacy)
    previous = legacy.read_bytes()
    assert existing_document_count(tmp_path) == 2
    assert not (tmp_path / INDEX_NAME).exists()
    def encode(texts):
        return [[1.0, 0.0] if "stored" in text.lower() else [0.0, 1.0] for text in texts]

    rag = RAGManager(str(tmp_path), embedding_function=encode)
    assert not rag.fallback_mode
    assert rag.get_stats()["document_count"] == 2
    rows = rag.search("stored", filter_metadata={"source": "updated"}, min_relevance=0.1, raise_on_error=True)
    assert [row["id"] for row in rows] == ["doc"]
    assert rows[0]["text"] == "Stored document"
    assert rows[0]["metadata"] == {"source": "updated", "visible": False, "tags": ["reference"]}
    assert rag.search("recent", min_relevance=0.1)[0]["id"] == "recent"

    rag.clear_collection()
    rag.close()
    assert RAGManager(str(tmp_path), embedding_function=encode).get_stats()["document_count"] == 0
    assert legacy.read_bytes() == previous


def test_reopened_index_rejects_replaced_database_link(tmp_path):
    import pytest

    folder = tmp_path / "index"
    rag = RAGManager(str(folder), embedding_function=lambda texts: [[1.0, 0.0] for _ in texts])
    assert rag.add_documents(["Original"])
    original = folder / INDEX_NAME
    moved = tmp_path / "saved.sqlite3"
    original.rename(moved)
    try:
        original.symlink_to(moved)
    except OSError:
        pytest.skip("File symlinks are unavailable")
    before = moved.read_bytes()
    with pytest.raises(RuntimeError, match="Local index query failed"):
        rag.search("Original", raise_on_error=True)
    assert moved.read_bytes() == before
