# Architecture Overview

> **Status:** Current | **Version:** v1.4.12 | **Last Updated:** 2026-12-04 | **Last Reviewed:** 2026-12-04

CrawlLama is designed as a modular, local-first research platform. Its architecture prioritizes privacy, extensibility, and robust error handling.

## Directory Structure

- **`api/`**: Modular FastAPI REST server (`routers/`, `middleware.py`, `dependencies.py`, `security_config.py`, `sessions.py`, `startup.py`, `models.py`).
- **`cli/`**: Interactive CLI commands (`/help`, `/settings`, `/export-report`, ...), bootstrap, and settings editor.
- **`core/`**: Core engine — `agent/` (`SearchAgent`), `adaptive_hops.py`, `langgraph_agent.py`, `hallu/` (hallucination detection), `memory/` (persistent OSINT store), `osint/` (+ `sources/`), `health/` (monitoring & test dashboard), and API security managers (CSRF, RBAC, audit logging, API keys).
- **`arena/`**: Model Arena & regression harness (`python -m arena`, deterministic suites + live answer A/B with LLM judge).
- **`tools/`**: External tool modules (Web Search, Search Ranking, Wikipedia, Page Reader, ChromaDB RAG, OSINT tools).
- **`utils/`**: Shared utilities for logging, validation, SSRF-safe HTTP (`safe_fetch.py`), Tor mode (`tor_mode.py`), rate limiting, and resource monitoring.
- **`plugins/`**: Directory for allowlisted, SHA-256-verified extensions.
- **`data/`**: Runtime storage for caches, embeddings, session files, encrypted exports, and audit logs.
- **`tests/`**: Comprehensive test suite covering unit, integration, OSINT, quality, arena, and security scenarios.

## Component Stack

### Large Language Model (LLM)
- **Local Provider (default):** Ollama (`qwen3:8b`, alternatives: `qwen3:4b`, `deepseek-r1:8b`, `llama3.1:8b`) via `core/llm_client.py`.
- **Optional Cloud Providers:** OpenAI, Anthropic, and Groq via `core/cloud_llm_client.py` (with Tor SOCKS support via `httpx[socks]`).

### Agent Orchestration
- **Adaptive Agent:** Dynamically selects agent complexity based on query intent.
- **Multi-Hop Agent:** Uses LangGraph for iterative research and self-critique.
- **Context Manager:** Tracks token usage and manages conversation windows using `tiktoken`.

### Retrieval Augmented Generation (RAG)
- **Vector Database:** ChromaDB.
- **Embeddings:** Sentence Transformers (Local).
- **Functionality:** Provides long-term memory and document-based answering.

### OSINT Intelligence Suite
- **Modules:** Email, phone, IP, social, domain, and company intelligence (`core/osint/`).
- **Sources:** Pluggable breach-data source connectors (e.g. HIBP, LeakCheck, IntelX) and compliance handling.

### Health Monitoring
- **System:** Live dashboard and component checks (`core/health/`) covering Ollama, RAG, cache, and tools.

### Persistence and Caching
- **Sessions:** JSON persistence (`data/session.json`) in CLI mode; isolated per-principal sessions (`api/sessions.py`) in the REST API.
- **Memory Store:** Persistent JSON store (`core/memory/`, `data/memory.json`) with atomic writes and corrupt-file recovery.
- **Cache:** TTL-based JSON cache with atomic sync/async writes and LRU size eviction (`core/cache.py`).
- **Distributed State (optional):** Redis for atomic `WATCH`/`MULTI` rate limiting, RBAC, and CSRF storage (automatic in-memory fallback).

## Execution Flow

1. **Input:** User query received via CLI or REST API.
2. **Analysis:** Adaptive complexity detector evaluates the query.
3. **Execution:**
    - Simple queries: Routed to the standard Search Agent.
    - Complex queries: Routed to the LangGraph Multi-Hop Agent.
4. **Tool Use:** Agents utilize the Tool Registry to gather real-time data.
5. **Synthesis:** Findings are processed, critiqued for hallucinations, and synthesized.
6. **Output:** Formatted Markdown response is returned to the user.

## Security Model

- **Local Execution:** No data leaves the machine except for unavoidable web searches.
- **Input Sanitization:** All user inputs are validated before processing.
- **Rate Limiting:** Protects external APIs and local resources.
- **Plugin Verification:** Mandatory allowlisting and SHA256 hash verification for plugin code.
- **API Security:** CSRF tokens, role-based access control (RBAC), audit logging, and API key management protect the REST API.
- **Tor Mode (optional):** Routes all outbound web traffic through a Tor SOCKS5 proxy (`utils/tor_mode.py`) with startup circuit verification and remote DNS resolution to prevent leaks.

---
[Back to Home](Home.md)
