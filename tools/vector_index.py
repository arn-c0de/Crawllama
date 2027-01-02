"""SQLite storage and exact cosine retrieval for local RAG documents."""
import heapq
import json
import math
import operator
import re
import sqlite3
import time
import uuid
from collections.abc import Callable, Iterator
from datetime import UTC, datetime
from pathlib import Path
from threading import Lock

from tools.documents import PASSAGE_CHARS, IndexFull, UploadConflict, UploadEmpty, UploadPart, split_text
from tools.minilm import MiniLMEncoder
from tools.rag_legacy import LEGACY_INDEX_NAME, apply_legacy_documents, legacy_document_count
from utils.private_files import open_private_regular, open_private_sqlite, regular_file_revision
from utils.secure_hash import hmac_sha256_hex

INDEX_NAME = "vectors.sqlite3"
_COMPARISONS = {"$gt": operator.gt, "$gte": operator.ge, "$lt": operator.lt, "$lte": operator.le}
_FIELDS = ("ids", "documents", "metadatas", "distances")
_UPLOAD_TTL = 3600

# File names, settings and versions ("vectors.sqlite3", "TOR_MODE", "3.14") mean nothing
# to the encoder. Passages containing them rank as if they were this much closer.
_EXACT_TERM = re.compile(r"(?=\S*(?:\d|\w[_./-]\w))\w[\w./-]{2,}\w")
_EXACT_TERM_BONUS = 0.3
_MAX_EXACT_TERMS = 8
_MAX_PENDING_UPLOADS = 8
_MIN_PASSAGE_CHARS = 200
_MAX_UPLOAD_RECEIPTS = 128

_SCHEMA = """
CREATE TABLE IF NOT EXISTS collections (
    name TEXT PRIMARY KEY, dimension INTEGER CHECK (dimension > 0), encoder TEXT
);
CREATE TABLE IF NOT EXISTS documents (
    collection TEXT NOT NULL REFERENCES collections(name),
    id TEXT NOT NULL, text TEXT NOT NULL, metadata TEXT NOT NULL, vector BLOB,
    PRIMARY KEY (collection, id)
);
CREATE INDEX IF NOT EXISTS documents_pending ON documents(collection) WHERE vector IS NULL;
CREATE TABLE IF NOT EXISTS document_uploads (
    collection TEXT NOT NULL REFERENCES collections(name),
    id TEXT NOT NULL, source TEXT NOT NULL, owner TEXT NOT NULL,
    parts INTEGER NOT NULL, next_part INTEGER NOT NULL, updated REAL NOT NULL,
    PRIMARY KEY (collection, id)
);
CREATE UNIQUE INDEX IF NOT EXISTS document_upload_active ON document_uploads(collection, source)
    WHERE next_part < parts;
CREATE TABLE IF NOT EXISTS document_upload_parts (
    collection TEXT NOT NULL, upload TEXT NOT NULL, part INTEGER NOT NULL, digest TEXT NOT NULL,
    PRIMARY KEY (collection, upload, part),
    FOREIGN KEY (collection, upload) REFERENCES document_uploads(collection, id) ON DELETE CASCADE
);
CREATE TABLE IF NOT EXISTS document_upload_passages (
    collection TEXT NOT NULL, upload TEXT NOT NULL, id TEXT NOT NULL, text TEXT NOT NULL, vector BLOB NOT NULL,
    PRIMARY KEY (collection, upload, id),
    FOREIGN KEY (collection, upload) REFERENCES document_uploads(collection, id) ON DELETE CASCADE
);
"""


def _finite_primitive(value: object) -> bool:
    return type(value) in (str, bool, int) or (type(value) is float and math.isfinite(value))


def validate_metadatas(metadatas: list[dict | None]) -> None:
    for metadata in metadatas:
        if metadata is None:
            continue
        if not isinstance(metadata, dict) or not metadata or not all(isinstance(key, str) for key in metadata):
            raise ValueError("Document metadata must contain named fields")
        if "chroma:document" in metadata:
            raise ValueError("Reserved document metadata field")
        for value in metadata.values():
            if isinstance(value, list):
                if not value or not all(_finite_primitive(item) and type(item) is type(value[0]) for item in value):
                    raise ValueError("Invalid metadata list")
            elif value is not None and not _finite_primitive(value):
                raise ValueError("Invalid metadata value")


def _equal(left, right) -> bool:
    return type(left) is type(right) and left == right


def _compile_filter(where: dict) -> Callable[[dict], bool]:
    if not isinstance(where, dict) or len(where) != 1:
        raise ValueError("Expected one metadata filter expression")
    key, operand = next(iter(where.items()))
    if key in ("$and", "$or"):
        if not isinstance(operand, list) or len(operand) < 2:
            raise ValueError("Metadata filter requires multiple expressions")
        children = [_compile_filter(item) for item in operand]
        combine = all if key == "$and" else any
        return lambda metadata: combine(match(metadata) for match in children)
    if not isinstance(key, str) or not key or key.startswith("$"):
        raise ValueError("Invalid metadata filter field")
    if _finite_primitive(operand):
        return lambda metadata: _equal(metadata.get(key), operand)
    if not isinstance(operand, dict) or len(operand) != 1:
        raise ValueError("Invalid metadata filter")
    operation, value = next(iter(operand.items()))
    if operation in ("$in", "$nin"):
        if not isinstance(value, list) or not value or not all(_finite_primitive(item) for item in value):
            raise ValueError("Invalid metadata membership filter")
        return lambda metadata: any(_equal(metadata.get(key), item) for item in value) == (operation == "$in")
    if not _finite_primitive(value):
        raise ValueError("Invalid metadata filter value")
    if operation in ("$eq", "$ne"):
        return lambda metadata: _equal(metadata.get(key), value) == (operation == "$eq")
    if operation in ("$contains", "$not_contains"):
        def match(metadata):
            actual = metadata.get(key)
            return isinstance(actual, list) and (
                any(_equal(item, value) for item in actual) == (operation == "$contains")
            )
        return match
    if operation in _COMPARISONS and type(value) in (int, float):
        compare = _COMPARISONS[operation]
        return lambda metadata: type(metadata.get(key)) in (int, float) and compare(metadata[key], value)
    raise ValueError("Unknown metadata filter operator")


def existing_document_count(directory: Path, name: str) -> int:
    path = directory / INDEX_NAME
    if regular_file_revision(path) is not None:
        with open_private_sqlite(path, read_only=True) as db:
            if db.execute("SELECT 1 FROM collections WHERE name = ?", (name,)).fetchone():
                return db.execute("SELECT COUNT(*) FROM documents WHERE collection = ?", (name,)).fetchone()[0]
    legacy = directory / LEGACY_INDEX_NAME
    return legacy_document_count(legacy, name) if regular_file_revision(legacy) is not None else 0


class VectorIndex:
    def __init__(self, directory: Path, name: str, encoder: Callable | None):
        self.name = name
        self.path = directory / INDEX_NAME
        self._encode_lock = Lock()
        self._encoder = encoder if encoder is not None else MiniLMEncoder(directory / ".models" / "all-MiniLM-L6-v2")
        directory.mkdir(mode=0o700, parents=True, exist_ok=True)
        with open(self.path, "ab", opener=open_private_regular):
            pass
        with open_private_sqlite(self.path) as db:
            db.executescript(_SCHEMA)
            db.execute("BEGIN IMMEDIATE")
            if all(column[1] != "encoder" for column in db.execute("PRAGMA table_info(collections)")):
                db.execute("ALTER TABLE collections ADD COLUMN encoder TEXT")
            inserted = db.execute("INSERT OR IGNORE INTO collections(name) VALUES (?)", (name,))
            legacy = directory / LEGACY_INDEX_NAME
            if inserted.rowcount and regular_file_revision(legacy) is not None:
                apply_legacy_documents(legacy, db, name)

    def _encode(self, texts: list[str]):
        import numpy as np

        vectors = np.asarray(self._encoder(texts), dtype=np.float32)
        if vectors.ndim != 2 or vectors.shape[0] != len(texts) or not vectors.shape[1] or not np.isfinite(vectors).all():
            raise ValueError("Invalid document embeddings")
        norms = np.linalg.norm(vectors.astype(np.float64), axis=1, keepdims=True)
        vectors = vectors / np.where(norms > 0, norms, 1)
        return vectors.astype("<f4")

    def _encoder_changed(self, db: sqlite3.Connection) -> bool:
        """True if the stored vectors come from another model. Unnamed encoders are not checked."""
        name = getattr(self._encoder, "name", None)
        if not isinstance(name, str):
            return False
        stored, = db.execute("SELECT encoder FROM collections WHERE name=?", (self.name,)).fetchone()
        # Indexes written before the column existed only know the built-in model
        return (stored or MiniLMEncoder.name) != name

    def _require_encoder(self, db: sqlite3.Connection) -> None:
        # Adopting again instead would make two processes delete each other's vectors forever
        if self._encoder_changed(db):
            raise RuntimeError("Another process uses this index with a different embedding model")

    def _adopt_encoder(self, db: sqlite3.Connection) -> None:
        """Discard vectors of another model in a write transaction. The texts stay and are encoded again."""
        if not self._encoder_changed(db):
            return
        db.execute("DELETE FROM document_uploads WHERE collection=? AND next_part < parts", (self.name,))
        db.execute("UPDATE documents SET vector=NULL WHERE collection=?", (self.name,))
        db.execute(
            "UPDATE collections SET dimension=NULL, encoder=? WHERE name=?", (self._encoder.name, self.name)
        )

    def _passages(self, text: str) -> list[str]:
        """Split a document so that the encoder reads every passage to its end.

        Tables, code and links take more tokens per character than prose. The
        end of such a passage would be stored but never found.
        """
        fits = getattr(self._encoder, "fits", None)

        def divide(passage: str, size: int) -> Iterator[str]:
            if fits is None or size < 2 * _MIN_PASSAGE_CHARS or fits(passage):
                yield passage
                return
            for part in split_text(passage, size // 2, size // 16):
                yield from divide(part, size // 2)

        return [part for passage in split_text(text) for part in divide(passage, PASSAGE_CHARS)]

    def _require_dimension(self, db: sqlite3.Connection, dimension: int) -> None:
        db.execute(
            "UPDATE collections SET dimension=? WHERE name=? AND dimension IS NULL", (dimension, self.name)
        )
        actual, = db.execute("SELECT dimension FROM collections WHERE name=?", (self.name,)).fetchone()
        if actual != dimension:
            raise ValueError("Embedding dimension differs from the collection")

    def add(self, *, documents: list[str], metadatas: list[dict | None], ids: list[str]) -> None:
        # Stored IDs are kept as they are, so don't spend time encoding them again
        with open_private_sqlite(self.path, read_only=True) as db:
            rows = [
                row for row in zip(ids, documents, metadatas, strict=True)
                if db.execute("SELECT 1 FROM documents WHERE collection=? AND id=?", (self.name, row[0])).fetchone() is None
            ]
        if not rows:
            return
        vectors = self._encode([text for _, text, _ in rows])
        with open_private_sqlite(self.path) as db:
            db.execute("BEGIN IMMEDIATE")
            self._adopt_encoder(db)
            self._require_dimension(db, vectors.shape[1])
            db.executemany(
                "INSERT OR IGNORE INTO documents(collection, id, text, metadata, vector) VALUES (?, ?, ?, ?, ?)",
                (
                    (self.name, doc_id, text, json.dumps(meta or {}, ensure_ascii=False, allow_nan=False), vector.tobytes())
                    for (doc_id, text, meta), vector in zip(rows, vectors, strict=True)
                ),
            )

    def _upload_state(self, db: sqlite3.Connection, part: UploadPart, digest: str, now: float) -> tuple[str | None, bool]:
        if part.upload is None:
            row = db.execute(
                "SELECT id, owner, parts, next_part FROM document_uploads WHERE collection=? AND source=? "
                "AND next_part < parts AND updated > ?",
                (self.name, part.source, now - _UPLOAD_TTL),
            ).fetchone()
            if row is None:
                return None, False
        else:
            row = db.execute(
                "SELECT id, owner, parts, next_part FROM document_uploads WHERE collection=? AND source=? "
                "AND id=? AND updated > ?",
                (self.name, part.source, part.upload, now - _UPLOAD_TTL),
            ).fetchone()
            if row is None:
                raise UploadConflict("Upload has expired or does not match this document")
        upload, owner, parts, next_part = row
        if owner != part.owner or parts != part.parts or part.part > next_part:
            raise UploadConflict("Upload owner, part count or part order does not match")
        if part.part == next_part:
            return upload, False
        receipt = db.execute(
            "SELECT digest FROM document_upload_parts WHERE collection=? AND upload=? AND part=?",
            (self.name, upload, part.part),
        ).fetchone()
        if receipt != (digest,):
            raise UploadConflict("This part was already uploaded with different text")
        return upload, True

    def _prune_uploads(self, db: sqlite3.Connection, now: float) -> None:
        db.execute(
            "DELETE FROM document_uploads WHERE collection=? AND updated <= ?",
            (self.name, now - _UPLOAD_TTL),
        )
        db.execute(
            "DELETE FROM document_uploads WHERE collection=? AND id IN (SELECT id FROM document_uploads "
            "WHERE collection=? AND next_part=parts ORDER BY updated DESC, id LIMIT -1 OFFSET ?)",
            (self.name, self.name, _MAX_UPLOAD_RECEIPTS),
        )

    def _check_upload_space(self, db: sqlite3.Connection, incoming: int, maximum: int, now: float) -> None:
        total, = db.execute(
            "SELECT (SELECT COUNT(*) FROM documents WHERE collection=?) + "
            "(SELECT COUNT(*) FROM document_upload_passages AS passage "
            "JOIN document_uploads AS upload ON upload.collection=passage.collection AND upload.id=passage.upload "
            "WHERE passage.collection=? AND upload.updated > ?)",
            (self.name, self.name, now - _UPLOAD_TTL),
        ).fetchone()
        if total + incoming > maximum:
            raise IndexFull("Document index capacity exceeded")

    def upload_part(self, part: UploadPart, *, max_passages: int) -> str:
        """Publish a complete source in the same transaction that stores its final part."""
        if not 0 <= part.part < part.parts or (part.part == 0) != (part.upload is None):
            raise UploadConflict("Invalid upload part")
        digest = hmac_sha256_hex(part.text)
        passages = self._passages(part.text)
        with open_private_sqlite(self.path, read_only=True) as db:
            now = time.time()
            upload, replay = self._upload_state(db, part, digest, now)
            if upload is not None and replay:
                return upload
            self._check_upload_space(db, len(passages), max_passages, now)

        vectors = self._encode(passages) if passages else None
        with open_private_sqlite(self.path) as db:
            db.execute("BEGIN IMMEDIATE")
            now = time.time()
            self._adopt_encoder(db)
            self._prune_uploads(db, now)
            upload, replay = self._upload_state(db, part, digest, now)
            if upload is not None and replay:
                return upload
            if upload is None:
                pending, = db.execute(
                    "SELECT COUNT(*) FROM document_uploads WHERE collection=? AND next_part < parts", (self.name,)
                ).fetchone()
                if pending >= _MAX_PENDING_UPLOADS:
                    raise UploadConflict("Too many unfinished document uploads")
                upload = uuid.uuid4().hex
                db.execute(
                    "INSERT INTO document_uploads VALUES (?, ?, ?, ?, ?, 0, ?)",
                    (self.name, upload, part.source, part.owner, part.parts, now),
                )
            self._check_upload_space(db, len(passages), max_passages, now)
            if vectors is not None:
                self._require_dimension(db, vectors.shape[1])
                db.executemany(
                    "INSERT INTO document_upload_passages VALUES (?, ?, ?, ?, ?)",
                    ((self.name, upload, f"{upload}:{part.part}:{i}", text, vector.tobytes())
                     for i, (text, vector) in enumerate(zip(passages, vectors, strict=True))),
                )
            db.execute(
                "INSERT INTO document_upload_parts VALUES (?, ?, ?, ?)", (self.name, upload, part.part, digest),
            )
            if part.part + 1 == part.parts:
                self._publish_upload(db, part.source, upload, now)
            db.execute(
                "UPDATE document_uploads SET next_part=?, updated=? WHERE collection=? AND id=?",
                (part.part + 1, now, self.name, upload),
            )
            self._prune_uploads(db, now)
            return upload

    def _publish_upload(self, db: sqlite3.Connection, source: str, upload: str, now: float) -> None:
        exists = db.execute(
            "SELECT 1 FROM document_upload_passages WHERE collection=? AND upload=? LIMIT 1", (self.name, upload),
        ).fetchone()
        if exists is None:
            raise UploadEmpty("The document contains no indexable text")
        db.execute(
            "DELETE FROM documents WHERE collection=? "
            "AND COALESCE(CAST(json_extract(metadata, '$.source') AS TEXT), 'unknown')=?",
            (self.name, source),
        )
        metadata = json.dumps({
            "source": source, "upload": upload,
            "added": datetime.fromtimestamp(now, UTC).isoformat(timespec="seconds"),
        }, ensure_ascii=False)
        db.execute(
            "INSERT INTO documents(collection, id, text, metadata, vector) "
            "SELECT collection, id, text, ?, vector FROM document_upload_passages WHERE collection=? AND upload=?",
            (metadata, self.name, upload),
        )
        db.execute("DELETE FROM document_upload_passages WHERE collection=? AND upload=?", (self.name, upload))

    def cancel_upload(self, source: str, upload: str, owner: str) -> int:
        with open_private_sqlite(self.path) as db:
            db.execute("BEGIN IMMEDIATE")
            self._prune_uploads(db, time.time())
            params = (self.name, source, upload, owner)
            count, = db.execute(
                "SELECT COUNT(*) FROM document_upload_passages WHERE collection=? AND upload IN ("
                "SELECT id FROM document_uploads WHERE collection=? AND source=? AND id=? AND owner=? AND next_part < parts)",
                (self.name, *params),
            ).fetchone()
            db.execute(
                "DELETE FROM document_uploads WHERE collection=? AND source=? AND id=? AND owner=? AND next_part < parts",
                params,
            )
            return count

    def _encode_migrated(self) -> None:
        """Compute missing vectors of migrated documents or after a change of the model.

        The model runs outside the write transactions, so other requests can use
        the index meanwhile. A later call continues an interrupted run.
        """
        with self._encode_lock:
            with open_private_sqlite(self.path) as db:
                db.execute("BEGIN IMMEDIATE")
                self._adopt_encoder(db)
            while True:
                with open_private_sqlite(self.path, read_only=True) as db:
                    rows = db.execute(
                        "SELECT id, text FROM documents WHERE collection=? AND vector IS NULL LIMIT 32", (self.name,)
                    ).fetchall()
                if not rows:
                    return
                vectors = self._encode([text for _, text in rows])
                with open_private_sqlite(self.path) as db:
                    db.execute("BEGIN IMMEDIATE")
                    self._require_encoder(db)
                    self._require_dimension(db, vectors.shape[1])
                    db.executemany(
                        "UPDATE documents SET vector=? WHERE collection=? AND id=? AND text=? AND vector IS NULL",
                        ((vector.tobytes(), self.name, *row) for row, vector in zip(rows, vectors, strict=True)),
                    )

    def _distances(
        self, db: sqlite3.Connection, vector, matches: Callable[[dict], bool] | None, terms: list[str],
    ) -> Iterator[tuple[float, float, int]]:
        """Rank (lower is better), distance and row number of every matching document."""
        import numpy as np

        # Metadata and texts cost more than the vectors: read them only for a filter or exact terms
        rows = db.execute(
            """SELECT rowid, vector, CASE WHEN ? THEN metadata END,
                      CASE WHEN ? THEN (
                          SELECT COUNT(*) FROM json_each(?) AS term WHERE instr(lower(documents.text), lower(term.value)) > 0
                      ) ELSE 0 END
               FROM documents WHERE collection=? AND vector IS NOT NULL""",
            (matches is not None, bool(terms), json.dumps(terms), self.name),
        )
        bonus = _EXACT_TERM_BONUS / max(1, len(terms))
        while group := rows.fetchmany(256):
            if matches is not None:
                group = [row for row in group if matches(json.loads(row[2]))]
                if not group:
                    continue
            vectors = np.frombuffer(b"".join(row[1] for row in group), dtype="<f4").reshape(len(group), vector.size)
            scores = np.clip(vectors @ vector, -1.0, 1.0)
            for row, distance in zip(group, (1.0 - scores.astype(np.float64)).tolist(), strict=True):
                yield distance - bonus * row[3], distance, row[0]

    def query(self, *, query_texts: list[str], n_results: int, where: dict | None = None) -> dict:
        if len(query_texts) != 1:
            raise ValueError("Expected one index query")
        matches = _compile_filter(where) if where else None
        if not self.count():
            return {key: [[]] for key in _FIELDS}
        (vector,) = self._encode(query_texts)
        with open_private_sqlite(self.path, read_only=True) as db:
            pending = self._encoder_changed(db) or db.execute(
                "SELECT 1 FROM documents WHERE collection=? AND vector IS NULL LIMIT 1", (self.name,)
            ).fetchone()
        if pending:
            self._encode_migrated()
        terms = list(dict.fromkeys(_EXACT_TERM.findall(query_texts[0])))[:_MAX_EXACT_TERMS]
        hits = []
        with open_private_sqlite(self.path, read_only=True) as db:
            db.execute("BEGIN")  # one snapshot for the ranking and the texts
            self._require_encoder(db)
            best = heapq.nsmallest(n_results, self._distances(db, vector, matches, terms), key=operator.itemgetter(0))
            for _, distance, rowid in best:
                doc_id, text, metadata = db.execute(
                    "SELECT id, text, metadata FROM documents WHERE rowid=?", (rowid,)
                ).fetchone()
                hits.append((doc_id, text, json.loads(metadata), distance))
        return {key: [[row[index] for row in hits]] for index, key in enumerate(_FIELDS)}

    def count(self) -> int:
        with open_private_sqlite(self.path, read_only=True) as db:
            return db.execute("SELECT COUNT(*) FROM documents WHERE collection=?", (self.name,)).fetchone()[0]

    def sources(self) -> list[dict]:
        """Documents grouped by their ``source``, newest first."""
        with open_private_sqlite(self.path, read_only=True) as db:
            rows = db.execute(
                "SELECT COALESCE(CAST(json_extract(metadata, '$.source') AS TEXT), 'unknown') AS source, COUNT(*), "
                "SUM(LENGTH(text)), MAX(json_extract(metadata, '$.added')) AS added "
                "FROM documents WHERE collection=? GROUP BY source ORDER BY added DESC, source", (self.name,)
            ).fetchall()
        return [{"name": name, "passages": count, "characters": size, "added": added} for name, count, size, added in rows]

    def remove_source(self, source: str, *, upload: str | None = None, except_upload: str | None = None) -> int:
        """Delete a source, or only one upload of it, or all but one. Returns the number of passages."""
        with open_private_sqlite(self.path) as db:
            db.execute("BEGIN IMMEDIATE")
            if upload is None and except_upload is None:
                db.execute("DELETE FROM document_uploads WHERE collection=? AND source=?", (self.name, source))
            return db.execute(
                "DELETE FROM documents WHERE collection=? "
                "AND COALESCE(CAST(json_extract(metadata, '$.source') AS TEXT), 'unknown')=? "
                "AND (? IS NULL OR json_extract(metadata, '$.upload') IS ?) "
                "AND (? IS NULL OR json_extract(metadata, '$.upload') IS NOT ?)",
                (self.name, source, upload, upload, except_upload, except_upload),
            ).rowcount

    def clear(self) -> None:
        with open_private_sqlite(self.path) as db:
            db.execute("BEGIN IMMEDIATE")
            db.execute("DELETE FROM document_uploads WHERE collection=?", (self.name,))
            db.execute("DELETE FROM documents WHERE collection=?", (self.name,))
            db.execute("UPDATE collections SET dimension=NULL WHERE name=?", (self.name,))
