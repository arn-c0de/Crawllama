"""RAG (Retrieval-Augmented Generation) with ChromaDB."""
import functools
import logging
import os
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

import chromadb
from chromadb.config import Settings

from utils.secure_hash import hmac_sha256_hex

logger = logging.getLogger("crawllama")

# Collection settings: cosine distance, so relevance = 1 - distance
_COLLECTION_METADATA = {"hnsw:space": "cosine"}

# Punctuation stripped from query tokens before keyword matching
_TOKEN_PUNCTUATION = ".,!?;:\"'()[]{}"

# Keyword-score bonus when the whole query occurs verbatim in a document
_EXACT_PHRASE_BONUS = 0.15


def _dedupe_by_id(texts: list[str], metadatas: list[dict], ids: list[str]):
    """Keep the first occurrence of each ID (order preserved)."""
    seen: set[str] = set()
    kept = [(t, m, i) for t, m, i in zip(texts, metadatas, ids, strict=False) if not (i in seen or seen.add(i))]
    return [t for t, _, _ in kept], [m for _, m, _ in kept], [i for _, _, i in kept]


def _fallback_stats() -> dict:
    return {"name": "fallback", "document_count": 0}


def _chroma_guarded(skipped: str, failed: str, default=lambda: None):
    """Shared ChromaDB guard for RAGManager methods (graceful degradation).

    In fallback mode (ChromaDB unavailable) log ``skipped`` and return
    ``default()``; an exception from the method is logged as ``failed`` and
    also yields ``default()`` instead of propagating.
    """
    def decorator(method):
        @functools.wraps(method)
        def wrapper(self, *args, **kwargs):
            if self.fallback_mode:
                logger.warning(f"ChromaDB not available - {skipped}")
                return default()
            try:
                return method(self, *args, **kwargs)
            except Exception as e:
                logger.error(f"{failed}: {e}")
                return default()
        return wrapper
    return decorator


class RAGManager:
    """Manages document storage and semantic search with ChromaDB."""

    def __init__(
        self,
        persist_dir: str = "data/embeddings",
        collection_name: str = "web_documents",
        batch_size: int = 100,
        max_workers: int = 4
    ):
        """
        Initialize RAG manager.

        Args:
            persist_dir: Directory to persist embeddings
            collection_name: Name of the collection
            batch_size: Batch size for processing documents
            max_workers: Max threads for parallel processing
        """
        persist_path = Path(persist_dir)
        persist_path.mkdir(parents=True, exist_ok=True)

        # Create models directory in project folder
        models_path = Path("data/models")
        models_path.mkdir(parents=True, exist_ok=True)

        # Set environment variable for ChromaDB to use project folder for models
        os.environ['CHROMA_CACHE_DIR'] = str(models_path.absolute())

        self.batch_size = batch_size
        self.max_workers = max_workers

        self.chroma_available = True
        self.fallback_mode = False
        
        try:
            # Create ChromaDB client with custom settings
            settings = Settings(
                persist_directory=str(persist_path),
                anonymized_telemetry=False
            )
            self.client = chromadb.PersistentClient(
                path=str(persist_path),
                settings=settings
            )
            self.collection = self.client.get_or_create_collection(
                name=collection_name,
                metadata=dict(_COLLECTION_METADATA)
            )
            logger.info(f"RAG initialized: collection={collection_name}, batch_size={batch_size}, models_dir={models_path}")

        except ImportError as e:
            logger.error(f"ChromaDB not available: {e}")
            self._enter_fallback_mode()
        except Exception as e:
            logger.error(f"Failed to initialize ChromaDB: {e} - enabling fallback mode")
            self._enter_fallback_mode()

    def _enter_fallback_mode(self) -> None:
        """Run without ChromaDB: guarded methods then return their defaults."""
        self.chroma_available = False
        self.fallback_mode = True
        self.client = None
        self.collection = None

    @_chroma_guarded("skipping document addition", "Failed to add documents")
    def add_documents(
        self,
        texts: list[str],
        metadatas: list[dict] | None = None,
        ids: list[str] | None = None,
        use_batch: bool = True
    ) -> None:
        """
        Add documents to the collection with optional batch processing.

        Args:
            texts: List of text documents
            metadatas: Optional metadata for each document
            ids: Optional custom IDs (auto-generated if not provided)
            use_batch: Use batch processing for large document sets
        """
        if not texts:
            logger.warning("No texts to add")
            return

        # Generate IDs if not provided
        if ids is None:
            ids = [hmac_sha256_hex(text) for text in texts]

        # Generate default metadata if not provided
        if metadatas is None:
            metadatas = [{"source": "unknown"} for _ in texts]

        # Duplicate IDs (e.g. the same text twice) make Chroma reject the whole add
        texts, metadatas, ids = _dedupe_by_id(texts, metadatas, ids)

        # Use batch processing for large sets
        if use_batch and len(texts) > self.batch_size:
            logger.info(f"Using batch processing for {len(texts)} documents")
            self._add_documents_batch(texts, metadatas, ids)
        else:
            self.collection.add(
                documents=texts,
                metadatas=metadatas,
                ids=ids
            )
            logger.info(f"Added {len(texts)} documents to RAG")

    def _add_documents_batch(
        self,
        texts: list[str],
        metadatas: list[dict],
        ids: list[str]
    ) -> None:
        """
        Add documents in batches for better memory management.

        Args:
            texts: List of text documents
            metadatas: List of metadata dicts
            ids: List of document IDs
        """
        total_docs = len(texts)
        added_count = 0

        for i in range(0, total_docs, self.batch_size):
            batch_end = min(i + self.batch_size, total_docs)
            batch_texts = texts[i:batch_end]
            batch_metadatas = metadatas[i:batch_end]
            batch_ids = ids[i:batch_end]

            try:
                self.collection.add(
                    documents=batch_texts,
                    metadatas=batch_metadatas,
                    ids=batch_ids
                )
                added_count += len(batch_texts)
                logger.info(f"Batch progress: {added_count}/{total_docs} documents")

            except Exception as e:
                logger.error(f"Failed to add batch {i}-{batch_end}: {e}")
                return  # Stop processing but don't crash

        logger.info(f"Batch processing complete: {added_count} documents added")

    @_chroma_guarded("returning empty search results", "RAG search failed", default=list)
    def search(
        self,
        query: str,
        top_k: int = 5,
        filter_metadata: dict | None = None,
        min_relevance: float = 0.0
    ) -> list[dict]:
        """
        Semantic search for relevant documents with relevance filtering.

        Args:
            query: Search query
            top_k: Number of results to return
            filter_metadata: Optional metadata filter
            min_relevance: Minimum relevance score (0-1, based on 1-distance)

        Returns:
            List of result dictionaries with text, metadata, distance, relevance
        """
        logger.info("RAG search (top_k=%s, min_relevance=%s)", top_k, min_relevance)

        query_params = {
            "query_texts": [query],
            "n_results": top_k
        }

        if filter_metadata:
            query_params["where"] = filter_metadata

        results = self.collection.query(**query_params)

        # Format results with relevance score
        formatted_results = []
        for text, metadata, distance, doc_id in zip(
            results["documents"][0],
            results["metadatas"][0],
            results["distances"][0],
            results["ids"][0],
            strict=False,
        ):
            relevance = 1.0 - distance  # Convert distance to relevance score

            # Filter by minimum relevance
            if relevance >= min_relevance:
                formatted_results.append({
                    "text": text,
                    "metadata": metadata,
                    "distance": distance,
                    "relevance": relevance,
                    "id": doc_id,
                })

        logger.info(f"Found {len(formatted_results)} relevant documents (after filtering)")
        return formatted_results

    def multi_query_search(
        self,
        queries: list[str],
        top_k: int = 5,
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
        logger.info(f"Multi-query search: {len(queries)} queries")

        all_results = []
        best_by_id: dict[str, dict] = {}

        # Use ThreadPoolExecutor for parallel searches
        with ThreadPoolExecutor(max_workers=self.max_workers) as executor:
            future_to_query = {
                executor.submit(self.search, query, top_k, filter_metadata): query
                for query in queries
            }

            for future in as_completed(future_to_query):
                try:
                    results = future.result()

                    if deduplicate:
                        # Keep each document's BEST score: the futures finish in
                        # arbitrary order, so "first seen" was a random variant.
                        for result in results:
                            kept = best_by_id.get(result["id"])
                            if kept is None or result.get("relevance", 0) > kept.get("relevance", 0):
                                best_by_id[result["id"]] = result
                    else:
                        all_results.extend(results)

                except Exception as e:
                    logger.error("Search failed (%s)", type(e).__name__)

        all_results.extend(best_by_id.values())

        # Sort by relevance
        all_results.sort(key=lambda x: x.get("relevance", 0), reverse=True)

        logger.info(f"Multi-query search complete: {len(all_results)} unique results")
        return all_results[:top_k]  # Return top results

    def hybrid_search(
        self,
        query: str,
        top_k: int = 5,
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
        weight = max(0.0, min(1.0, float(semantic_weight)))
        logger.info("Hybrid search (semantic_weight=%s)", weight)

        # Generate query variants for better candidate recall
        query_variants = [
            query,
            query.lower(),
            " ".join(query.split()[:3])  # First 3 words
        ]

        # Retrieve a broader candidate pool before re-ranking
        candidate_k = max(top_k * 2, top_k)
        candidates = self.multi_query_search(
            queries=query_variants,
            top_k=candidate_k,
            deduplicate=True
        )

        # Compute lexical keyword overlap + exact phrase bonus
        query_lower = query.lower().strip()
        query_tokens = {
            stripped
            for tok in query_lower.split()
            if len(stripped := tok.strip(_TOKEN_PUNCTUATION)) >= 2
        }

        blended = []
        for item in candidates:
            text_lower = (item.get("text") or "").lower()
            semantic_score = max(0.0, min(1.0, float(item.get("relevance", 0.0))))

            if query_tokens:
                matched = sum(1 for tok in query_tokens if tok in text_lower)
                keyword_score = matched / len(query_tokens)
                if query_lower and query_lower in text_lower:
                    keyword_score = min(1.0, keyword_score + _EXACT_PHRASE_BONUS)
            else:
                keyword_score = 0.0

            scored = dict(item)
            scored["keyword_score"] = keyword_score
            scored["hybrid_score"] = weight * semantic_score + (1.0 - weight) * keyword_score
            blended.append(scored)

        blended.sort(key=lambda r: r["hybrid_score"], reverse=True)
        return blended[:top_k]

    @_chroma_guarded("skipping document deletion", "Failed to delete documents")
    def delete_documents(self, ids: list[str]) -> None:
        """
        Delete documents by ID.

        Args:
            ids: List of document IDs to delete
        """
        self.collection.delete(ids=ids)
        logger.info(f"Deleted {len(ids)} documents")

    @_chroma_guarded("skipping collection clearing", "Failed to clear collection")
    def clear_collection(self) -> None:
        """Clear all documents from the collection."""
        self.client.delete_collection(self.collection.name)
        self.collection = self.client.create_collection(
            name=self.collection.name,
            metadata=dict(_COLLECTION_METADATA)
        )
        logger.info("Collection cleared")

    @_chroma_guarded("returning fallback stats", "Failed to get stats", default=_fallback_stats)
    def get_stats(self) -> dict:
        """
        Get collection statistics.

        Returns:
            Dictionary with stats
        """
        count = self.collection.count()
        return {
            "name": self.collection.name,
            "document_count": count
        }


def format_rag_results(results: list[dict], max_length: int = 300) -> str:
    """
    Format RAG search results for LLM consumption.

    Args:
        results: List of search result dictionaries
        max_length: Maximum text length per result

    Returns:
        Formatted string
    """
    if not results:
        return "No relevant documents found."

    formatted = []
    for i, result in enumerate(results, 1):
        source = result["metadata"].get("source", "unknown")
        relevance = result.get("relevance", 1.0 - result.get("distance", 1.0))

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
