"""Local search settings, query execution and ranking without opening the index."""
import logging
import math
from collections.abc import Callable, Iterable
from concurrent.futures import ThreadPoolExecutor
from contextvars import copy_context
from heapq import nlargest
from numbers import Real

logger = logging.getLogger("crawllama")

DEFAULT_TOP_K = 5
MAX_TOP_K = 20
NO_DOCUMENTS = "No relevant documents found."
INDEX_ERROR = "Local document search failed. Check the RAG configuration and local index."
EMBEDDING_ERROR = (
    "Local document search failed. The embedding model does not answer. "
    "Check that Ollama is running and the model is installed."
)

# Punctuation stripped from query tokens before keyword matching
_TOKEN_PUNCTUATION = ".,!?;:\"'()[]{}"

# Keyword-score bonus when the whole query occurs verbatim in a document
_EXACT_PHRASE_BONUS = 0.15


class EmbeddingUnavailable(RuntimeError):
    """The Ollama model in ``rag.ollama_embedding_model`` gave no usable answer. The index itself is fine."""


def configured_top_k(config: dict) -> int:
    """Apply the same range as the CLI, including for hand-edited config."""
    value = config.get("rag", {}).get("top_k", DEFAULT_TOP_K)
    if isinstance(value, str):
        try:
            value = int(value)
        except ValueError:
            return DEFAULT_TOP_K
    if isinstance(value, int) and not isinstance(value, bool) and 1 <= value <= MAX_TOP_K:
        return value
    return DEFAULT_TOP_K


def index_hits(reply: dict, min_relevance: float) -> list[dict]:
    """Decode a single index query, rejecting incomplete or misaligned rows."""
    columns = [reply[key] for key in ("documents", "metadatas", "distances", "ids")]
    if any(len(column) != 1 for column in columns):
        raise ValueError("Expected a single query result")

    hits = []
    for text, metadata, distance, doc_id in zip(*(column[0] for column in columns), strict=True):
        if not isinstance(text, str) or not isinstance(doc_id, str) or not doc_id.strip():
            raise ValueError("Invalid document or ID")
        if metadata is not None and not isinstance(metadata, dict):
            raise ValueError("Invalid document metadata")
        if isinstance(distance, bool) or not isinstance(distance, Real) or not math.isfinite(distance):
            raise ValueError("Invalid document distance")
        relevance = 1.0 - float(distance)
        if relevance >= min_relevance:
            hits.append({
                "text": text, "metadata": metadata or {}, "distance": distance,
                "relevance": relevance, "id": doc_id,
            })
    return hits


def search_variants(
    queries: list[str], search: Callable[[str], list[dict]], *,
    top_k: int, max_workers: int, deduplicate: bool,
) -> list[dict]:
    """Run distinct variants once and break score ties in request order."""
    variants = [q.strip() for q in queries if q.strip()]
    if not variants or top_k <= 0:
        return []
    unique = list(dict.fromkeys(variants))

    def lookup(query: str) -> list[dict]:
        try:
            return search(query)
        except Exception as exc:
            logger.warning("Search variant failed (%s)", type(exc).__name__)
            return []

    if len(unique) == 1 or max_workers <= 1:
        groups = {q: copy_context().run(lookup, q) for q in unique}
    else:
        with ThreadPoolExecutor(max_workers=min(len(unique), max_workers)) as pool:
            # Separate contexts prevent worker reuse from leaking query-local state.
            tasks = {q: pool.submit(copy_context().run, lookup, q) for q in unique}
            groups = {q: task.result() for q, task in tasks.items()}

    if deduplicate:
        best: dict[str, dict] = {}
        for rows in groups.values():
            for row in rows:
                previous = best.get(row["id"])
                if previous is None or row.get("relevance", 0) > previous.get("relevance", 0):
                    best[row["id"]] = row
        results: Iterable[dict] = best.values()
    else:
        results = (row for q in variants for row in groups[q])
    return nlargest(top_k, results, key=lambda row: row.get("relevance", 0))


def rank_hybrid(query: str, candidates: list[dict], top_k: int, semantic_weight: float) -> list[dict]:
    """Blend semantic relevance and lexical matches without changing original hits."""
    weight = max(0.0, min(1.0, float(semantic_weight)))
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
