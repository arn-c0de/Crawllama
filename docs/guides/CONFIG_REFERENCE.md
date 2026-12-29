# Configuration Reference (`config.json` & `.env`)

> **Status:** Current | **Version:** v1.4.12 | **Last Updated:** 2026-12-04 | **Last Reviewed:** 2026-12-04

---

**Navigation:** [Home](../../README.md) | [Docs](../README.md) | [Config Setup](../getting-started/CONFIG_SETUP.md) | [Tor Mode](TOR_MODE.md)

---

## Overview

CrawlLama splits configuration cleanly across two files:
- **`config.json`** (copied from [`config/config.json.example`](../../config/config.json.example), git-ignored) — runtime behavior, models, search, RAG, cache, plugins, OSINT, memory, Tor, security, hallucination detection, logging, paths, context limits, and UI.
- **`.env`** (copied from [`.env.example`](../../.env.example), git-ignored) — API keys, secrets, server bind settings, CORS/host lists, Redis URL, and Tor environment overrides.

You can also edit `config.json` interactively via `/settings` in the CLI or `PATCH /config` (admin role + CSRF token) via the REST API.

Use a UTF-8 JSON object with unique keys and finite numbers. The CLI and API
coordinate edits through a lock file beside the configuration, typically
`config.json.lock`. The process needs write access to the directory. A lock
file can remain after an edit and is safe to leave in place.

Interactive edits preserve unrelated changes on disk. A conflicting API
update returns HTTP 409. If another writer is active, retry after it finishes.
If the file changed outside the API, check the saved value and restart the API
to pick up the host configuration before editing it again. Editors that
ignore the lock can still race with the final file replacement.

---

## `config.json` Full Schema Reference

### 1. `llm` — Language Model Settings

| Key | Type | Default (`config.json.example`) | Description |
|-----|------|----------------------------------|-------------|
| `provider` | `string` | `"ollama"` | LLM backend: `"ollama"`, `"openai"`, `"anthropic"`, `"groq"` |
| `base_url` | `string` | `"http://127.0.0.1:11434"` | Ollama server URL (used when `provider == "ollama"`) |
| `model` | `string` | `"qwen3:8b"` | Model identifier for the selected provider |
| `temperature` | `float` | `0.7` | Sampling temperature (`0.0` deterministic – `1.0+` creative) |
| `max_tokens` | `int` | `2048` | Maximum tokens generated per response |
| `context_window` | `int` | `0` | Context window override (`0` = auto-detect via `core/model_registry.py`) |
| `stream` | `bool` | `true` | Enable streaming output where supported |
| `timeout` | `int` | `120` | Request timeout in seconds |
| `keep_alive` | `string`/`int` | `"10m"` | How long Ollama keeps the model in RAM/VRAM after the last request (`"30s"`, `"10m"`, seconds as int; `0` = unload right away, negative = keep loaded). Unload immediately with `crawllama --stop` |
| `unload_on_exit` | `bool` | `false` | Unload the model when CrawlLama exits (ignored for a negative keep_alive). Off by default because another process, such as the API server, may use the same model |
| `max_requests_per_minute` | `int` | `60` | Client-side LLM rate limit |

The Ollama server address can include an HTTP(S) reverse proxy prefix or an
IPv6 host, such as `http://[::1]:11434`. Omit query parameters and fragments.
Startup uses one successful `/api/tags` response for both the connection check
and the list of installed models. The CLI treats an omitted model tag as
`:latest`, including for registry names that contain a port.

For text chats, the clients reserve the requested output limit and estimate
input size at four characters per token. When space runs out, they remove
the oldest turns from the outgoing request first. If necessary, they shorten
the latest question in the middle to retain its ending. Separate system and
developer instructions stay intact. If these leave no room for the question,
reduce `max_tokens` or shorten the instructions. Structured content such as
image blocks bypasses this text estimate.

### 2. `search` — Web Search Settings

| Key | Type | Default | Description |
|-----|------|---------|-------------|
| `provider` | `string` | `"duckduckgo"` | Primary search provider (`"duckduckgo"`, `"brave"`, `"serper"`) |
| `max_results` | `int` | `25` | Requested max search results per query (DuckDuckGo often caps at ~10) |
| `session_max_results` | `int` | `8` | Max search results stored in session history |
| `context_max_results` | `int` | `6` | Max search results injected into LLM context |
| `max_snippet_chars` | `int` | `220` | Truncation length per search snippet |
| `region` | `string` | `"de-de"` | Default DDGS search region (`"de-de"`, `"us-en"`, `"wt-wt"`, ...) |
| `ranking_profile` | `string` | `"auto"` | Re-ranking profile: `"auto"`, `"balanced"`, `"strict_factual"`, `"osint"` |
| `timeout` | `int` | `10` | Search HTTP timeout in seconds |
| `fallback_providers` | `list[str]` | `["brave", "serper"]` | Fallback providers tried in order when the primary fails or returns empty |

### 3. `rag` — Retrieval-Augmented Generation (ChromaDB)

| Key | Type | Default | Description |
|-----|------|---------|-------------|
| `enabled` | `bool` | `true` | Enable embedded ChromaDB RAG tool (`tools/rag.py`) |
| `embedding_model` | `string` | `"nomic-embed-text"` | **Currently not used.** `tools/rag.py` uses ChromaDB's built-in embedding model (`all-MiniLM-L6-v2`, ONNX, downloaded once to `~/.cache/chroma/onnx_models/`), not Ollama |
| `chunk_size` | `int` | `500` | Target chunk size in tokens (`core/context_manager.py`) |
| `chunk_overlap` | `int` | `50` | Overlap between consecutive chunks in tokens |
| `top_k` | `int` | `10` | Default number of RAG results retrieved |

### 4. `cache` — Response & Page Cache

| Key | Type | Default | Description |
|-----|------|---------|-------------|
| `enabled` | `bool` | `true` | Enable local cache (`core/cache.py`) |
| `ttl_hours` | `int` | `24` | Cache entry lifetime in hours |
| `max_size_mb` | `int` | `500` | Maximum cache size in MB (LRU eviction) |
| `storage` | `string` | `"json"` | Cache storage backend |
| `clear_on_startup` | `bool` | `false` | Clear cache automatically when CrawlLama starts |

The cache measures the complete UTF-8 JSON entry against the size limit
before writing. An oversized value leaves the previous entry and other keys
intact. Maintenance scans only regular files named with a 64-character
lowercase hexadecimal key and the `.json` extension. Keep that filename
pattern reserved for cache entries.

Cache managers sharing a directory coordinate writes within the same process.
They check the file revision before serving an in-memory hit so other writers
can replace or remove entries. This does not provide a cross-process transaction.

### 5. `plugins` — Plugin Allowlist & Integrity Verification

Each key under `"plugins"` is a plugin filename (without `.py`) inside `plugins/`:

| Key | Type | Default (`example_plugin`) | Description |
|-----|------|----------------------------|-------------|
| `plugins.<name>.enabled` | `bool` | `false` | Must be `true` for `PluginManager` (and `POST /plugins/{name}/load`) to load the plugin |
| `plugins.<name>.sha256` | `string` | `"9b109089..."` | Mandatory SHA-256 hex digest of `plugins/<name>.py` verified before execution |
| `plugins.<name>.*` | `any` | — | Additional plugin-specific settings passed to `Plugin.initialize(config)` |

### 6. `osint` — OSINT & Breach Intelligence

| Key | Type | Default | Description |
|-----|------|---------|-------------|
| `max_results` | `int` | `25` | Max search results for `site:` and OSINT searches |
| `session_max_results` | `int` | `8` | Max OSINT results retained in session |
| `context_max_results` | `int` | `6` | Max OSINT results injected into context (clamped `5..10` in Company Intel) |
| `max_snippet_chars` | `int` | `220` | Max characters per OSINT snippet |
| `email_search_limit` | `int` | `50` | Hourly compliance limit for email intelligence queries |
| `phone_search_limit` | `int` | `50` | Hourly compliance limit for phone intelligence queries |
| `general_osint_limit` | `int` | `100` | Hourly compliance limit for general OSINT queries |
| `breach_sources` | `dict` | see below | Per-source `{ "enabled": bool, "priority": int }` for `hibp`, `leakcheck`, `intelx`, `dehashed`, `snusbase`, `github`, `local_db`, `paste` |
| `safesearch` | `string` | `"strict"` | DuckDuckGo safesearch level: `"off"`, `"moderate"`, `"strict"` |
| `ranking_profile` | `string` | `"auto"` | Re-ranking profile for OSINT queries |

### 7. `memory` — Persistent OSINT Memory Store

| Key | Type | Default | Description |
|-----|------|---------|-------------|
| `enabled` | `bool` | `true` | Enable persistent memory store (`core/memory/`) |
| `auto_clear_on_clear` | `bool` | `false` | Whether `/clear` also clears memory (`false` = memory persists) |
| `max_entries` | `int` | `1000` | Maximum stored entries quota |
| `max_file_size_mb` | `int` | `10` | Maximum `memory.json` file size in MB |
| `file_path` | `string` | `"data/memory.json"` | Path to the JSON memory store |

Use a regular file for the memory store. Keep the adjacent `.commit.lock`
file in place while CrawlLama is running. CLI and API writers share this lock
and reject changes based on an outdated copy. Refresh or reopen the store
before retrying a failed update.

JSON imports accept UTF-8 with or without a byte order mark. Duplicate keys
and non-finite numbers cause the import to fail without changing the store.
At startup, CrawlLama checks an invalid store again under the write lock.
If it is still invalid, CrawlLama preserves the original as `memory.json.corrupt`
(with a unique suffix if needed) and initializes an empty store. Keep these
backups private because they can contain the original notes.

### 8. `tor` — Global Tor SOCKS5 Proxy

| Key | Type | Default | Description |
|-----|------|---------|-------------|
| `enabled` | `bool` | `false` | Enable Tor mode (overridden by `TOR_MODE` env var) |
| `socks_host` | `string` | `"127.0.0.1"` | Tor SOCKS5 host (overridden by `TOR_SOCKS_HOST`) |
| `socks_port` | `int` | `9050` | Tor SOCKS5 port (overridden by `TOR_SOCKS_PORT`) |

See [Tor Mode Guide](TOR_MODE.md) for details.

### 9. `security` — Crawling & Context Security

| Key | Type | Default | Description |
|-----|------|---------|-------------|
| `warn_external_requests` | `bool` | `true` | Log warnings on external network requests |
| `allowed_domains` | `list[str]` | `[]` | Optional domain allowlist (empty = all non-blacklisted public domains) |
| `max_context_length` | `int` | `6000` | Max character/context length bound |

### 10. `hallucination_detection` — Quality Control

| Key | Type | Default | Description |
|-----|------|---------|-------------|
| `enabled` | `bool` | `false` | Off by default for performance in `config.json.example` & `OllamaClient` (direct `create_detector()` calls default to `true`) |
| `detection_level` | `string` | `"medium"` | Sensitivity: `"low"`, `"medium"`, `"high"` |
| `hallucination_threshold` | `float` | `0.7` | Score threshold (`0.0–1.0`) to flag a hallucination |
| `context_alignment_threshold` | `float` | `0.4` | Minimum acceptable context alignment (`0.0–1.0`) |
| `fact_confidence_threshold` | `float` | `0.6` | Minimum confidence for verified factual claims |
| `fact_checking_enabled` | `bool` | `true` | Enable external fact-checking |
| `context_analysis_enabled` | `bool` | `true` | Enable context overlap & contradiction checks |
| `max_processing_time` | `float` | `10.0` | Time budget per check in seconds |
| `cache_enabled` | `bool` | `true` | Enable LRU caching for checks |
| `batch_size` | `int` | `5` | Max claims checked per batch |
| `warning_mode` | `string` | `"flag_response"` | Action on detection: `"silent"`, `"log"`, `"flag_response"`, `"block"` |
| `fact_checker.wikipedia_check` | `bool` | `true` | Verify claims against Wikipedia |
| `fact_checker.web_search_check` | `bool` | `false` | Verify claims via web search |
| `fact_checker.min_claim_length` | `int` | `10` | Minimum claim character length |
| `fact_checker.wikipedia_timeout` | `float` | `5.0` | Timeout per Wikipedia API call (seconds) |
| `fact_checker.max_cache_size` | `int` | `100` | Max cached fact-check entries |
| `context_analyzer.min_context_overlap` | `float` | `0.3` | Minimum concept overlap with context |
| `context_analyzer.contradiction_threshold` | `float` | `0.7` | Contradiction sensitivity threshold |

### 11. `logging`, `paths`, `context_limits`, `ui`

| Section / Key | Type | Default | Description |
|---------------|------|---------|-------------|
| `logging.level` | `string` | `"INFO"` | Log level (`DEBUG`, `INFO`, `WARNING`, `ERROR`) |
| `logging.file` | `string` | `"logs/app.log"` | Application log path |
| `logging.format` | `string` | `"json"` | Log output format |
| `paths.cache_dir` | `string` | `"data/cache"` | Web/response cache directory |
| `paths.embeddings_dir` | `string` | `"data/embeddings"` | ChromaDB persistence directory |
| `paths.session_file` | `string` | `"data/session.json"` | CLI session persistence file |
| `paths.logs_dir` | `string` | `"logs"` | Log directory |
| `context_limits.small` / `medium` / `large` / `xlarge` / `max_storage` | `int` | `1500` / `2500` / `3500` / `5000` / `3000` | Context budget tiers |
| `ui.show_adaptive_report` | `bool` | `true` | Display the Adaptive Intelligence Report panel in the CLI |

Use a regular file for `paths.session_file`. CrawlLama coordinates saves and
deletions through a neighboring `.lock` file. If another instance changes the
session, copy any unsaved answers before running `/load`. If another instance
deleted the file, `/clear` resets the local conversation and cache so you can
start again. Check the memory clearing settings before using this command.

---

## Environment Variables (`.env`) Reference

| Group | Variable | Required | Description |
|-------|----------|----------|-------------|
| **Search** | `BRAVE_API_KEY`, `SERPER_API_KEY` | Optional | Fallback web search API keys |
| **OSINT** | `HIBP_API_KEY`, `LEAKCHECK_API_KEY`, `DEHASHED_USERNAME`, `DEHASHED_API_KEY`, `SNUSBASE_API_KEY`, `GITHUB_TOKEN` | Optional | Breach/leak source credentials |
| **LinkedIn** | `LINKEDIN_EMAIL`, `LINKEDIN_PASSWORD` | Optional | Optional LinkedIn API credentials (`uv sync --extra linkedin`) |
| **Cloud LLMs** | `OPENAI_API_KEY`, `ANTHROPIC_API_KEY`, `GROQ_API_KEY` | Optional | Cloud LLM provider API keys |
| **Proxy / Tor** | `HTTP_PROXY`, `HTTPS_PROXY`, `NO_PROXY`, `TOR_MODE`, `TOR_SOCKS_HOST`, `TOR_SOCKS_PORT` | Optional | Outbound proxy & Tor overrides |
| **API Server** | `CRAWLLAMA_HOST`, `CRAWLLAMA_PORT` | Optional | Bind address/port (default `127.0.0.1:8000`) |
| **API Security** | `CRAWLLAMA_API_KEY` | Production | Master API key (min 32 chars) |
| **API Security** | `CRAWLLAMA_DEV_MODE` | Optional | `true` disables auth/CSRF on loopback only (never in production) |
| **API Security** | `SECURITY_STRICT_MODE` | Optional | `true` aborts startup on insecure production config |
| **API Security** | `RATE_LIMIT`, `RATE_LIMIT_SECRET`, `HMAC_KEY` | Recommended | Rate limit (req/min) and persistent HMAC secrets |
| **API Security** | `ALLOWED_ORIGINS`, `ALLOWED_HOSTS` | Production | Comma-separated CORS origins (no `*`) and allowed hostnames |
| **Redis** | `REDIS_URL` | Optional | Distributed rate limiting, RBAC & CSRF store (in-memory fallback if unset) |
