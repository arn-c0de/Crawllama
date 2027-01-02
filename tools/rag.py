"""RAG (Retrieval-Augmented Generation) with a local vector index."""
import functools
import logging
from collections.abc import Callable
from pathlib import Path

from tools.documents import PASSAGE_CHARS
from tools.rag_search import (
    DEFAULT_TOP_K,
    NO_DOCUMENTS,
    EmbeddingUnavailable,
    index_hits,
    rank_hybrid,
    search_variants,
)
from tools.vector_index import VectorIndex, validate_metadatas
from tools.vector_index import existing_document_count as _document_count
from utils.secure_hash import hmac_sha256_hex

logger = logging.getLogger("crawllama")

DEFAULT_COLLECTION_NAME = "web_documents"


def _validate_documents(texts: list[str], metadatas: list[dict | None] | None, ids: list[str] | None) -> None:
    """Reject malformed input before embedding or writing any batch."""
    if not isinstance(texts, list) or not texts:
        raise ValueError("Expected a nonempty document list")
    for name, values in (("metadatas", metadatas), ("ids", ids)):
        if values is not None and (not isinstance(values, list) or len(values) != len(texts)):
            raise ValueError(f"Expected one {name} item per document")
    for values in (texts, ids):
        if values is not None and any(not isinstance(value, str) or not value.strip() for value in values):
            raise ValueError("Documents and IDs must be nonempty strings")
    if metadatas is not None:
        validate_metadatas(metadatas)


def _dedupe_by_id(
    texts: list[str], metadatas: list[dict | None], ids: list[str]
) -> tuple[list[str], list[dict | None], list[str]]:
    """Keep the first document and metadata for each ID, in input order."""
    seen: set[str] = set()
    documents, metadata, document_ids = [], [], []
    for text, meta, doc_id in zip(texts, metadatas, ids, strict=True):
        if doc_id in seen:
            continue
        seen.add(doc_id)
        documents.append(text)
        metadata.append(meta)
        document_ids.append(doc_id)
    return documents, metadata, document_ids


def _fallback_stats() -> dict:
    return {"name": "fallback", "document_count": 0}


def _index_guarded(skipped: str, failed: str, default=lambda: None):
    """Shared index guard for RAGManager methods (graceful degradation).

    In fallback mode (index unavailable) log ``skipped`` and return
    ``default()``; an exception from the method is logged as ``failed`` and
    also yields ``default()`` instead of propagating.
    """
    def decorator(method):
        @functools.wraps(method)
        def wrapper(self, *args, **kwargs):
            if self.fallback_mode:
                logger.warning(f"Local index not available - {skipped}")
                return default()
            try:
                return method(self, *args, **kwargs)
            except Exception as e:
                logger.error("%s (%s)", failed, type(e).__name__)
                return default()
        return wrapper
    return decorator


def existing_document_count(directory: Path) -> int:
    """Inspect an initialized local index without creating a collection or loading a model."""
    return _document_count(directory, DEFAULT_COLLECTION_NAME)


class RAGManager:
    """Manages document storage and semantic search with a local vector index."""

    def __init__(
        self,
        persist_dir: str = "data/embeddings",
        collection_name: str = DEFAULT_COLLECTION_NAME,
        batch_size: int = 100,
        max_workers: int = 4,
        *,
        embedding_function: Callable | None = None,
    ):
        """
        Initialize RAG manager.

        Args:
            persist_dir: Directory to persist embeddings
            collection_name: Name of the collection
            batch_size: Batch size for processing documents
            max_workers: Max threads for parallel processing
            embedding_function: Optional local encoder for this collection.
        """
        self.batch_size = batch_size
        self.max_workers = max_workers
        self.collection: VectorIndex | None = None
        self.fallback_mode = False

        try:
            self.collection = VectorIndex(Path(persist_dir), collection_name, embedding_function)
            logger.info("RAG initialized: collection=%s, batch_size=%s", collection_name, batch_size)
        except Exception as exc:
            logger.error("Failed to initialize the local index (%s) - enabling fallback", type(exc).__name__)
            self.close()

    def close(self) -> None:
        """Release the encoder and local collection."""
        self.collection = None
        self.fallback_mode = True

    def _index(self) -> VectorIndex:
        """The open index; fails by name once it is closed or could not be opened."""
        if self.collection is None:
            raise RuntimeError("Local index not available")
        return self.collection

    @_index_guarded("skipping document addition", "Failed to add documents", default=bool)
    def add_documents(
        self,
        texts: list[str],
        metadatas: list[dict | None] | None = None,
        ids: list[str] | None = None,
        use_batch: bool = True
    ) -> bool:
        """
        Add documents to the collection with optional batch processing.

        Args:
            texts: List of text documents
            metadatas: Optional metadata for each document
            ids: Optional custom IDs (auto-generated if not provided)
            use_batch: Use batch processing for large document sets
        """
        _validate_documents(texts, metadatas, ids)
        if ids is None:
            ids = [hmac_sha256_hex(text) for text in texts]
        if metadatas is None:
            metadatas = [{"source": "unknown"} for _ in texts]

        # Deduplicate across the whole request, including batch boundaries.
        texts, metadatas, ids = _dedupe_by_id(texts, metadatas, ids)
        total = len(texts)
        size = self.batch_size if use_batch else total
        if size <= 0:
            logger.warning("RAG batch size must be positive")
            return False

        # Stop on the first write error and report failure.
        for start in range(0, total, size):
            batch = slice(start, start + size)
            self._index().add(documents=texts[batch], metadatas=metadatas[batch], ids=ids[batch])
            logger.info("Added %d/%d documents to RAG", min(start + size, total), total)
        return True

    def search(
        self,
        query: str,
        top_k: int = DEFAULT_TOP_K,
        filter_metadata: dict | None = None,
        min_relevance: float = 0.0,
        *,
        raise_on_error: bool = False,
    ) -> list[dict]:
        """
        Semantic search for relevant documents with relevance filtering.

        Args:
            query: Search query
            top_k: Number of results to return
            filter_metadata: Optional metadata filter
            min_relevance: Minimum relevance score (0-1, based on 1-distance)
            raise_on_error: Distinguish index errors from successful empty searches.

        Returns:
            List of result dictionaries with text, metadata, distance, relevance
        """
        if top_k <= 0 or not query.strip():
            return []
        try:
            if self.fallback_mode:
                raise RuntimeError("Index unavailable")
            return self._query_index(query, top_k, filter_metadata, min_relevance)
        except EmbeddingUnavailable:  # already logged with the reason
            if raise_on_error:
                raise
            return []
        except Exception as exc:
            logger.error("RAG search failed (%s)", type(exc).__name__)
            if raise_on_error:
                raise RuntimeError("Local index query failed") from None
            return []

    def _query_index(
        self, query: str, top_k: int, filter_metadata: dict | None, min_relevance: float,
    ) -> list[dict]:
        index = self._index()
        if filter_metadata:
            results = index.query(query_texts=[query], n_results=top_k, where=filter_metadata)
        else:
            results = index.query(query_texts=[query], n_results=top_k)

        formatted_results = index_hits(results, min_relevance)
        logger.info(f"Found {len(formatted_results)} relevant documents (after filtering)")
        return formatted_results

    def multi_query_search(
        self,
        queries: list[str],
        top_k: int = DEFAULT_TOP_K,
        filter_metadata: dict | None = None,
        deduplicate: bool = True
    ) -> list[dict]:
        """
        Perform parallel searches for multiple queries and combine results.

        Args:
            queries: List of search queries
            top_k: Number of results per query
            filter_metadata: Optional metadata filter
            deduplicate: Remove duplicate documents from results

        Returns:
            Combined list of unique results sorted by relevance
        """
        return search_variants(
            queries, lambda query: self.search(query, top_k, filter_metadata),
            top_k=top_k, max_workers=self.max_workers, deduplicate=deduplicate,
        )

    def hybrid_search(
        self,
        query: str,
        top_k: int = DEFAULT_TOP_K,
        semantic_weight: float = 0.7
    ) -> list[dict]:
        """
        Hybrid search combining semantic similarity and lexical keyword overlap.

        Args:
            query: Search query
            top_k: Number of results to return
            semantic_weight: Weight for semantic score in [0.0, 1.0];
                the remaining (1 - semantic_weight) weights keyword overlap.

        Returns:
            Blended search results sorted by ``hybrid_score`` descending
        """
        if top_k <= 0 or not query.strip():
            return []
        variants = [query, query.lower(), " ".join(query.split()[:3])]
        candidates = self.multi_query_search(variants, top_k=top_k * 2)
        return rank_hybrid(query, candidates, top_k, semantic_weight)

    def list_sources(self) -> list[dict]:
        """Documents by source. Unlike the search methods, this raises on errors."""
        return self._index().sources()

    def remove_source(self, source: str, *, upload: str | None = None, except_upload: str | None = None) -> int:
        """Delete a source and return the number of removed passages. Raises on errors."""
        return self._index().remove_source(source, upload=upload, except_upload=except_upload)

    @_index_guarded("skipping collection clearing", "Failed to clear collection")
    def clear_collection(self) -> None:
        """Clear all documents from the collection."""
        self._index().clear()
        logger.info("Collection cleared")

    @_index_guarded("returning fallback stats", "Failed to get stats", default=_fallback_stats)
    def get_stats(self) -> dict:
        """
        Get collection statistics.

        Returns:
            Dictionary with stats
        """
        index = self._index()
        return {
            "name": index.name,
            "document_count": index.count()
        }


def format_rag_results(results: list[dict], max_length: int = PASSAGE_CHARS) -> str:
    """
    Format RAG search results for LLM consumption.

    Args:
        results: List of search result dictionaries
        max_length: Maximum text length per result

    Returns:
        Formatted string
    """
    if not results:
        return NO_DOCUMENTS

    formatted = []
    for i, result in enumerate(results, 1):
        source = (result.get("metadata") or {}).get("source", "unknown")
        relevance = result["relevance"] if "relevance" in result else 1.0 - result.get("distance", 1.0)

        # Truncate text intelligently (try to break at sentence)
        text = result['text']
        if len(text) > max_length:
            text = text[:max_length]
            last_period = text.rfind('.')
            if last_period > max_length * 0.7:  # If period is reasonably close to end
                text = text[:last_period + 1]
            else:
                text += "..."

        formatted.append(f"{i}. [Source: {source}] (Relevance: {relevance:.2f})")
        formatted.append(f"   {text}\n")

    return "\n".join(formatted)
