"""Read documents and metadata from a legacy Chroma SQLite snapshot."""
import json
import sqlite3
from collections import defaultdict
from contextlib import contextmanager
from pathlib import Path

from utils.private_files import open_private_sqlite

LEGACY_INDEX_NAME = "chroma.sqlite3"


@contextmanager
def legacy_snapshot(path: Path):
    with open_private_sqlite(path, read_only=True) as db:
        db.execute("BEGIN")
        yield db


def _collection(db: sqlite3.Connection, name: str):
    return db.execute(
        """SELECT collections.id, segments.id, max_seq_id.seq_id
           FROM collections
           JOIN databases ON databases.id = collections.database_id
           LEFT JOIN segments ON segments.collection = collections.id AND segments.scope = 'METADATA'
           LEFT JOIN max_seq_id ON max_seq_id.segment_id = segments.id
           WHERE collections.name = ? AND databases.name = 'default_database'
             AND databases.tenant_id = 'default_tenant'""",
        (name,),
    ).fetchone()


def _metadata_value(string, integer, floating, boolean):
    if boolean is not None:
        return bool(boolean)
    return next(value for value in (string, integer, floating) if value is not None)


def _metadata(db: sqlite3.Connection, ids: list[int], array_table: bool) -> dict:
    parameters = (json.dumps(ids),)
    values: defaultdict[int, dict] = defaultdict(dict)
    for record_id, key, *columns in db.execute(
        """SELECT id, key, string_value, int_value, float_value, bool_value
           FROM embedding_metadata WHERE id IN (SELECT value FROM json_each(?))""",
        parameters,
    ):
        values[record_id][key] = _metadata_value(*columns)
    if array_table:
        for record_id, key, *columns in db.execute(
            """SELECT id, key, string_value, int_value, float_value, bool_value
               FROM embedding_metadata_array WHERE id IN (SELECT value FROM json_each(?)) ORDER BY rowid""",
            parameters,
        ):
            values[record_id].setdefault(key, []).append(_metadata_value(*columns))
    return values


def _split_document(data: dict) -> tuple[str | None, dict]:
    text = data.pop("chroma:document", None)
    data.pop("chroma:uri", None)
    return text, data


def apply_legacy_documents(path: Path, target: sqlite3.Connection, name: str) -> None:
    """Import the committed records and pending SQLite queue in source order.

    The caller owns the destination transaction. Legacy vector files are never
    opened. The destination computes vectors from the original documents.
    """
    with legacy_snapshot(path) as source:
        collection = _collection(source, name)
        if collection is None:
            return
        collection_id, segment_id, sequence = collection
        if segment_id is None:
            raise ValueError("Legacy RAG collection has no metadata segment")
        array_table = source.execute(
            "SELECT 1 FROM sqlite_schema WHERE name = 'embedding_metadata_array' AND type = 'table'"
        ).fetchone() is not None
        rows = source.execute(
            "SELECT id, embedding_id FROM embeddings WHERE segment_id = ? ORDER BY id", (segment_id,)
        )
        while batch := rows.fetchmany(128):
            metadata = _metadata(source, [row[0] for row in batch], array_table)
            for record_id, document_id in batch:
                text, fields = _split_document(metadata[record_id])
                _store_document(target, name, document_id, text, fields)

        if isinstance(sequence, bytes):
            sequence = int.from_bytes(sequence, "big")
        topic_suffix = "/" + collection_id
        for operation, document_id, payload in source.execute(
            """SELECT operation, id, metadata FROM embeddings_queue
               WHERE seq_id > ? AND substr(topic, -?) = ? ORDER BY seq_id""",
            (sequence or 0, len(topic_suffix), topic_suffix),
        ):
            _apply_pending(target, name, operation, document_id, payload)


def _store_document(target, name: str, document_id: str, text: str | None, metadata: dict) -> None:
    if not isinstance(text, str):
        raise ValueError("Legacy RAG document is missing its text")
    target.execute(
        """INSERT INTO documents(collection, id, text, metadata) VALUES (?, ?, ?, ?)
           ON CONFLICT(collection, id) DO UPDATE SET text=excluded.text, metadata=excluded.metadata""",
        (name, document_id, text, json.dumps(metadata, ensure_ascii=False, allow_nan=False)),
    )


def _apply_pending(target, name: str, operation: int, document_id: str, payload: str | None) -> None:
    if operation == 3:
        target.execute("DELETE FROM documents WHERE collection = ? AND id = ?", (name, document_id))
        return
    if operation not in (0, 1, 2):
        raise ValueError("Unsupported legacy RAG queue operation")
    old = target.execute(
        "SELECT text, metadata FROM documents WHERE collection = ? AND id = ?", (name, document_id)
    ).fetchone()
    if (operation == 0 and old is not None) or (operation == 1 and old is None):
        return
    text, changes = _split_document(json.loads(payload or "{}"))
    fields = json.loads(old[1]) if old else {}
    fields.update(changes)
    fields = {key: value for key, value in fields.items() if value is not None}
    if text is None and old is not None:
        text = old[0]
    _store_document(target, name, document_id, text, fields)


def legacy_document_count(path: Path, name: str) -> int:
    with legacy_snapshot(path) as db:
        collection = _collection(db, name)
        if collection is None:
            return 0
        if collection[1] is None:
            raise ValueError("Legacy RAG collection has no metadata segment")
        return db.execute("SELECT COUNT(*) FROM embeddings WHERE segment_id=?", (collection[1],)).fetchone()[0]
