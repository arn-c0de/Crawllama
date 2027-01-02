# RAG Implementation - Complete Analysis

> **Status:** Current | **Version:** v1.4.12 | **Last Updated:** 2027-01-01 | **Last Reviewed:** 2027-01-01

---

**Navigation:** [Home](../../README.md) | [Docs](../README.md) | [Config Reference](CONFIG_REFERENCE.md) | [OSINT Usage](../osint/OSINT_USAGE.md)

---

## Overview

CrawlLama can answer questions from your own documents with RAG (Retrieval Augmented Generation). Documents are stored in a local **SQLite** vector index, found by semantic search and passed to the LLM as context.

- Documents must be added explicitly from Python. Web search results are **not** indexed, and neither the CLI nor the REST API has a command for adding documents.
- The index is separate from the **memory store** (`core/memory/`, JSON file `data/memory.json`), which holds structured OSINT data such as emails, phones and IPs and is not used for RAG.
- There is one index for the whole installation. All API users search the same documents.

| Component | File | Function |
|-----------|------|----------|
| `RAGManager` | `tools/rag.py` | Index, `add_documents`, searches, `clear_collection`, `get_stats` |
| Search helpers | `tools/rag_search.py` | `top_k` validation, result checks, multi-query and hybrid ranking |
| `ToolRegistry` | `tools/tool_registry.py` | Opens the index on first use, provides the `rag_search` tool |
| `SearchAgent.add_to_knowledge_base` | `core/agent/agent.py` | Public method for adding documents |
| `ContextManager` | `core/context_manager.py` | Prompt building and token budget |

## Query Workflow

1. **Tool choice:** wording such as "my files" or "local documents" selects `rag_search` directly. Otherwise the LLM router chooses between `web_search`, `wiki_lookup`, `rag_search`, plugin tools and no tool.
2. **Search:** The local MiniLM encoder embeds the query and returns the `rag.top_k` nearest documents by cosine distance (`relevance = 1 - distance`).
3. **Formatting:** each hit becomes `1. [Source: <source>] (Relevance: 0.92)` followed by at most 300 characters of text, cut at a sentence end where possible.
4. **Prompt:** the context manager combines system prompt, context and question. If space is short, it shortens the context first.
5. **Answer:** the configured LLM answers. With a cloud provider, the excerpts are sent to that provider.

If nothing matches, the agent replies `No relevant documents found.` If the index fails, it asks you to check the RAG configuration. In both cases it does not call the LLM for an answer, and a question about local documents is never sent to a web search.

## Vector Store

- **Location:** `paths.embeddings_dir` (default `data/embeddings/`), file `vectors.sqlite3`, collection `web_documents`, exact cosine distance. Changes are saved automatically.
- **Embedding model:** Local `all-MiniLM-L6-v2` (ONNX). CrawlLama verifies the downloaded archive and model file digests. First use may download about 80 MB into `paths.embeddings_dir/.models/`. For offline use, copy this model directory from an initialized installation. Verified files already in the old MiniLM cache are also reused. `RAGManager(embedding_function=...)` accepts another local encoder.
- **Unavailable index:** if the index cannot be opened, RAG is disabled until restart and everything else keeps working. Errors during a single search do not switch RAG off.

### Upgrade from ChromaDB

Stop older CrawlLama processes before upgrading so they finish writing the legacy database. When CrawlLama opens a collection for the first time, it imports its documents, IDs and metadata from `chroma.sqlite3` into `vectors.sqlite3`. The first search rebuilds the vectors locally in batches. The old database remains available as a backup. Clearing a collection in the new index leaves that backup intact.

## Adding Documents

```python
import json

from core.agent import SearchAgent

with open("config.json", encoding="utf-8") as f:
    agent = SearchAgent(config=json.load(f))

stored = agent.add_to_knowledge_base(
    texts=["RAG combines retrieval with generation.", "SQLite can store local vector data."],
    metadatas=[{"source": "https://example.com/rag"}, {"source": "notes/vector-index.md"}],
)
```

- **No automatic chunking:** each text is stored as one document, and only the first 300 characters of a hit reach the LLM. Split long texts first, for example with `agent.context_manager.split_into_chunks(text, chunk_size=75, overlap=10)` (sizes in tokens; it prefers sentence ends).
- **Validation:** every text and ID must be nonblank and the lists must have the same length. Invalid input returns `False` without writing. Metadata defaults to `{"source": "unknown"}`.
- **Duplicates:** the ID defaults to an HMAC-SHA3-256 of the text, so the same text is stored once. Within a request the first occurrence of an ID wins.
- **Batches:** documents are written in batches of 100. If a later batch fails, the method returns `False`, but earlier batches may already be saved.
- **Updates:** there is no method to change a document. `RAGManager.clear_collection()` empties the whole index.

`RAGManager.add_documents(texts, metadatas, ids, use_batch)` offers custom IDs and unbatched writes.

## Searching from Python

```python
from tools.rag import RAGManager

rag = RAGManager()
hits = rag.search("What is a vector database?", top_k=5, min_relevance=0.5)
for hit in hits:
    print(f"[{hit['relevance']:.2f}] {hit['metadata'].get('source')}: {hit['text'][:100]}")

rag.multi_query_search(["vector database", "embedding storage"], top_k=10)
rag.hybrid_search("vector index features", top_k=5, semantic_weight=0.7)
```

Each hit has `text`, `metadata`, `distance`, `relevance` and `id`.

| Method | Behavior |
|--------|----------|
| `search` | Semantic search. `filter_metadata` takes a metadata filter such as `{"source": "local"}` or `{"score": {"$gte": 0.8}}`, `min_relevance` defaults to 0. An index failure returns an empty list unless `raise_on_error=True` |
| `multi_query_search` | Runs each distinct query once with up to 4 workers and keeps the best score per document. Ties follow input order. A failed variant does not affect the others. `deduplicate=False` keeps repeated hits |
| `hybrid_search` | Searches the query, its lowercase form and its first three words, then ranks by `semantic_weight * relevance + (1 - semantic_weight) * keyword overlap`, with a bonus for the exact phrase |

The agent's `rag_search` tool uses `search` only. Multi-query and hybrid search are available in Python.

## Configuration

| Key | Default | Effect |
|-----|---------|--------|
| `rag.enabled` | `true` | Offer the `rag_search` tool |
| `rag.top_k` | `10` in `config.json.example` | Documents per search, 1-20; missing or invalid values fall back to 5 |
| `paths.embeddings_dir` | `data/embeddings` | Index location |
| `rag.embedding_model`, `rag.chunk_size`, `rag.chunk_overlap` | - | Currently **not used** |

## Search in other languages

The built-in model `all-MiniLM-L6-v2` was trained on English. In a test with 32 questions about this documentation, it found the right document for 18 of 19 English questions, but only for 8 of 13 German ones. With `qwen3-embedding:0.6b` it was 18 of 19 and 13 of 13.

```bash
ollama pull qwen3-embedding:0.6b
```

Then enter the model under `/settings` > `rag`. It is tested before it is stored; `built-in` switches back. Or set it in `config.json`:

```json
"rag": { "ollama_embedding_model": "qwen3-embedding:0.6b" }
```

- The first search after a change encodes all stored documents again. This takes a few minutes for thousands of passages. The documents themselves are kept, and an empty value switches back.
- The model needs about 1.4 GB of memory next to the language model. While Ollama is not running, searches and uploads fail with a message that names the model as the cause.
- Passages and questions are sent to the Ollama server in `llm.base_url`. If that is another computer, your documents leave this one.
