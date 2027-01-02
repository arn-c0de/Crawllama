# Configuration Reference (`config.json` & `.env`)

> **Status:** Current | **Version:** v1.5.0 | **Last Updated:** 2027-01-01 | **Last Reviewed:** 2027-01-01

**Navigation:** [Home](../../README.md) | [Docs](../README.md) | [Config Setup](../getting-started/CONFIG_SETUP.md) | [Tor Mode](TOR_MODE.md)

---

## Overview

- **`config.json`** (template: [`config/config.json.example`](../../config/config.json.example)): runtime settings. Edit it directly, with `/settings` in the CLI, or with `PATCH /config` in the REST API.
- **`.env`** (template: [`.env.example`](../../.env.example)): API keys, secrets, server settings and Tor overrides.

Both files are git-ignored. Restart CrawlLama after editing them.

### Editing Rules

- `config.json` must be a UTF-8 JSON object with unique keys and finite numbers.
- The CLI and API coordinate edits through a lock file next to the configuration (`config.json.lock`). The process needs write access to the directory. A leftover lock file is harmless. Editors that ignore the lock can still overwrite a concurrent change.
- Interactive edits preserve unrelated changes on disk.
- `PATCH /config` needs the admin role and a CSRF token. It changes existing keys only and keeps their type. Configure `paths.*`, `plugins.*`, `logging.file`, `memory.file_path`, `llm.base_url` and `tor.*` on the host. The API returns HTTP 403 for edits to these settings.
- HTTP 409 means that the file is busy, unreadable or has changed on the host. Retry if another writer is active. Otherwise check the saved value and restart the API before editing again.

### Automatic Token Limits

At startup, the CLI adjusts the limits when `llm.max_tokens` is missing or still belongs to the untouched defaults of the other provider type, and saves the result to `config.json`:

| Setting | Ollama (replaces 2048 / 6000) | Cloud (replaces 16000 / 16000) |
|---------|----------------------------------|----------------------------------|
| `llm.max_tokens` | 16000 | 2048 |
| `security.max_context_length` | 16000 | 6000 |
| `context_limits` small / medium / large / xlarge / max_storage | 4000 / 6000 / 8000 / 12000 / 8000 | 1500 / 2500 / 3500 / 5000 / 3000 |

The pairs in the header are `llm.max_tokens` and `security.max_context_length`. Both must match (or `max_context_length` must be missing). The template contains 2048 and 6000, so a fresh Ollama installation is raised on the first start. Every other combination is your own choice and is kept, for example 2048 with the Ollama context length of 16000.

---

## `config.json` Settings

"Default" is the value in `config.json.example`. Settings marked **Not used** can be set, but no code reads them at present.

### 1. `llm` — Language Model Settings

| Key | Type | Default (`config.json.example`) | Description |
|-----|------|----------------------------------|-------------|
| `provider` | `string` | `"ollama"` | LLM backend: `"ollama"`, `"openai"`, `"anthropic"`, `"groq"` |
| `base_url` | `string` | `"http://127.0.0.1:11434"` | Ollama server URL (used when `provider == "ollama"`) |
| `model` | `string` | `"qwen3:8b"` | Model identifier for the selected provider |
| `temperature` | `float` | `0.7` | Sampling temperature (`0.0` deterministic – `1.0+` creative) |
| `max_tokens` | `int` | `2048` | Maximum tokens generated per response |
| `context_window` | `int` | `0` | Context window override (`0` = look up the model in `core/model_registry.py`). An Ollama model never gets more than it supports |
| `think` | `bool` | not set | Ollama only: force reasoning on or off for final answers of thinking models such as qwen3. Without it, the model decides |
| `stream` | `bool` | `true` | Enable streaming output where supported |
| `timeout` | `int` | `120` | Ollama request timeout in seconds |
| `keep_alive` | `string`/`int` | `"10m"` | How long Ollama keeps the model in RAM/VRAM after the last request (`"30s"`, `"10m"`, seconds as int; `0` = unload right away, negative = keep loaded). Unload immediately with `crawllama --stop` |
| `unload_on_exit` | `bool` | `false` | Unload the model, and the one in `rag.ollama_embedding_model`, when CrawlLama exits, if it used them (ignored for a negative keep_alive). Off by default because another process, such as the API server, may use the same model |
| `max_requests_per_minute` | `int` | `60` | Client-side rate limit for Ollama requests (`0` = unlimited) |

- **The window never exceeds what an Ollama model supports.** CrawlLama asks Ollama for the limit when an agent starts and reduces a larger `context_window` with a warning in the log. Without this, Ollama would cut the prompt silently. `/model` shows the limit of each installed model.
- **Unknown Ollama models get a context window of 4096 tokens.** Together with a high `max_tokens`, this leaves little room for the question and its context, so set `context_window` for such models. A value above the model's own limit is lowered to it, and the answer then gets at most a quarter of the window. `qwen3:4b` and `phi3:14b` are known with 32768; set a smaller window if memory runs out.
- `base_url` can include an HTTP(S) reverse proxy prefix or an IPv6 host such as `http://[::1]:11434`. Omit query parameters and fragments.
- The CLI treats a model name without a tag as `:latest`, including registry names that contain a port.
- Text chats reserve `max_tokens` for the answer and estimate the input at four characters per token. When space runs out, the oldest turns are removed first, then the latest question is shortened in the middle. System instructions stay intact. If they leave no room for the question, reduce `max_tokens`. Structured content such as image blocks bypasses this estimate.

### 2. `search` — Web Search Settings

| Key | Type | Default | Description |
|-----|------|---------|-------------|
| `provider` | `string` | `"duckduckgo"` | Primary search provider (`"duckduckgo"`, `"brave"`, `"serper"`, `"searxng"`) |
| `max_results` | `int` | `25` | Requested max search results per query (DuckDuckGo often caps at ~10) |
| `session_max_results` | `int` | `8` | Max search results stored in session history |
| `context_max_results` | `int` | `6` | Max search results injected into LLM context |
| `max_snippet_chars` | `int` | `220` | Truncation length per search snippet |
| `region` | `string` | `"de-de"` | Default DDGS search region (`"de-de"`, `"us-en"`, `"wt-wt"`, ...) |
| `ranking_profile` | `string` | `"auto"` | Re-ranking profile: `"auto"`, `"balanced"`, `"strict_factual"`, `"osint"` |
| `timeout` | `int` | `10` | Search HTTP timeout in seconds |
| `fallback_providers` | `list[str]` | `["brave", "serper"]` | Fallback providers tried in order when the primary fails or returns empty |
| `safesearch` | `string` | not set (`"moderate"`) | DuckDuckGo safesearch level: `"off"`, `"moderate"`, `"strict"` |

An unknown provider name in `provider` or `fallback_providers` disables web search.

### 3. `rag` — Retrieval-Augmented Generation (SQLite)

| Key | Type | Default | Description |
|-----|------|---------|-------------|
| `enabled` | `bool` | `true` | Enable local SQLite RAG tool (`tools/rag.py`) |
| `ollama_embedding_model` | `string` | `""` | Ollama model for the document search, e.g. `"qwen3-embedding:0.6b"`. Empty: the built-in, English `all-MiniLM-L6-v2`. See [RAG analysis](RAG_ANALYSIS.md#search-in-other-languages) |
| `embedding_model` | `string` | `"nomic-embed-text"` | **Not used.** `tools/rag.py` runs the local `all-MiniLM-L6-v2` ONNX model |
| `chunk_size` | `int` | `500` | **Not used.** The code uses its own chunk defaults |
| `chunk_overlap` | `int` | `50` | **Not used**, see `chunk_size` |
| `top_k` | `int` | `10` | Number of RAG results retrieved (1–20; other values fall back to 5) |

### 4. `cache` — Response & Page Cache

| Key | Type | Default | Description |
|-----|------|---------|-------------|
| `enabled` | `bool` | `true` | Enable local cache (`core/cache.py`) |
| `ttl_hours` | `int` | `24` | Cache entry lifetime in hours |
| `max_size_mb` | `int` | `500` | Maximum cache size in MB (LRU eviction) |
| `storage` | `string` | `"json"` | **Not used.** Entries are always JSON files |
| `clear_on_startup` | `bool` | `false` | Clear cache automatically when CrawlLama starts |

- The size limit counts the complete JSON entry. A value that is too large is not stored and leaves the previous entry intact.
- When the limit is reached, eviction frees space down to 90 %. Several processes sharing a cache can exceed the limit briefly.
- Maintenance only touches files named `<64 lowercase hex characters>.json`. Do not store your own files with that pattern in the cache directory.
- Cache managers in one process coordinate their writes and notice files changed by other processes. There is no transaction across processes.

### 5. `plugins` — Plugin Allowlist & Integrity Verification

Each key under `"plugins"` is a plugin filename (without `.py`) inside `plugins/`:

| Key | Type | Default (`example_plugin`) | Description |
|-----|------|----------------------------|-------------|
| `plugins.<name>.enabled` | `bool` | `false` | Must be `true` for `PluginManager` (and `POST /plugins/{name}/load`) to load the plugin |
| `plugins.<name>.sha256` | `string` | `"b3a1d59a..."` | Mandatory SHA-256 hex digest of `plugins/<name>.py`, verified before execution. Recalculate it after every change to the file |
| `plugins.<name>.*` | `any` | — | Additional plugin-specific settings passed to `Plugin.initialize(config)` |

The digest in `config/config.json.example` matches the shipped `plugins/example_plugin.py`. After any change to a plugin file, replace it with the output of `sha256sum plugins/<name>.py`.

### 6. `osint` — OSINT & Breach Intelligence

| Key | Type | Default | Description |
|-----|------|---------|-------------|
| `enabled` | `bool` | `true` | `false` switches off all OSINT lookups |
| `max_results` | `int` | `25` | Max search results for `site:` and OSINT searches |
| `session_max_results` | `int` | `8` | Max OSINT results retained in session |
| `context_max_results` | `int` | `6` | Max OSINT results injected into context (clamped `5..10` in Company Intel) |
| `max_snippet_chars` | `int` | `220` | Max characters per OSINT snippet |
| `email_search_limit` | `int` | `50` | Hourly compliance limit for email intelligence queries |
| `phone_search_limit` | `int` | `50` | Hourly compliance limit for phone intelligence queries |
| `general_osint_limit` | `int` | `100` | Hourly compliance limit for general OSINT queries, and for IP and username lookups (each counted separately) |
| `breach_sources` | `dict` | all enabled except `paste` | Per-source `{ "enabled": bool, "priority": int }` for `hibp`, `leakcheck`, `intelx`, `dehashed`, `snusbase`, `github`, `local_db`, `paste`. Lower numbers run first. `paste` has no effect because no provider is implemented |
| `safesearch` | `string` | `"strict"` | DuckDuckGo safesearch level for OSINT searches: `"off"`, `"moderate"`, `"strict"` |
| `ranking_profile` | `string` | `"auto"` | Re-ranking profile for OSINT queries |

### 7. `memory` — Persistent OSINT Memory Store

| Key | Type | Default | Description |
|-----|------|---------|-------------|
| `enabled` | `bool` | `true` | **Not used.** The memory store is always available |
| `auto_clear_on_clear` | `bool` | `false` | Whether `/clear` also clears memory (`false` = memory persists) |
| `max_entries` | `int` | `1000` | **Not used.** Fixed limits apply: 100 entries per user and 1000 in total, each per category |
| `max_file_size_mb` | `int` | `10` | **Not used** |
| `file_path` | `string` | `"data/memory.json"` | **Not used.** The path is always `data/memory.json` |

- `data/memory.json` must be a regular file. Keep the adjacent `.commit.lock` file while CrawlLama is running. CLI and API writers share this lock and reject changes based on an outdated copy. Refresh or reopen the store before retrying a failed update.
- JSON imports accept UTF-8 with or without a byte order mark. Duplicate keys and non-finite numbers make the import fail without changing the store.
- If the store is invalid at startup, CrawlLama keeps the original as `memory.json.corrupt` (with a unique suffix if needed) and starts with an empty store. Keep these backups private because they can contain the original notes.

### 8. `tor` — Global Tor SOCKS5 Proxy

| Key | Type | Default | Description |
|-----|------|---------|-------------|
| `enabled` | `bool` | `false` | Enable Tor mode (overridden by `TOR_MODE`) |
| `socks_host` | `string` | `"127.0.0.1"` | Tor SOCKS5 host (overridden by `TOR_SOCKS_HOST`) |
| `socks_port` | `int` | `9050` | Tor SOCKS5 port (overridden by `TOR_SOCKS_PORT`) |

See [Tor Mode Guide](TOR_MODE.md) for details.

### 9. `security` — Crawling & Context Security

| Key | Type | Default | Description |
|-----|------|---------|-------------|
| `warn_external_requests` | `bool` | `true` | **Not used** |
| `allowed_domains` | `list[str]` | `[]` | Optional domain allowlist (empty = all non-blacklisted public domains). Subdomains are included |
| `max_context_length` | `int` | `6000` | Shown by `/context/status`. Prompt sizes come from `llm.context_window` and `context_limits` |
| `respect_robots` | `bool` | not set (`true`) | Follow `robots.txt` |
| `requests_per_second` | `float` | not set (`1.0`) | Crawler rate limit per domain |
| `use_proxy` | `bool` | not set (`true`) | Use the proxy from the environment for page fetching |
| `user_agent` | `string` | not set | User-Agent of the crawler |

### 10. `hallucination_detection` — Quality Control

> The CLI and the API apply this section to answers from **Ollama**. Cloud clients do not support the check. With `fact_checker.wikipedia_check`, words from the answer are sent to Wikipedia. Some keys have no effect, see [Hallucination Detection](HALLUCINATION_DETECTION.md).

| Key | Type | Default | Description |
|-----|------|---------|-------------|
| `enabled` | `bool` | `false` | Turn detection on. `OllamaClient` defaults to `false`, direct `create_detector()` calls to `true` |
| `hallucination_threshold` | `float` | `0.7` | Score threshold (`0.0–1.0`) to flag a hallucination |
| `context_alignment_threshold` | `float` | `0.4` | Minimum acceptable context alignment (`0.0–1.0`) |
| `fact_checking_enabled` | `bool` | `true` | Enable external fact-checking |
| `context_analysis_enabled` | `bool` | `true` | Enable context overlap & contradiction checks |
| `warning_mode` | `string` | `"flag_response"` | Action on detection: `"silent"`, `"log"`, `"flag_response"`, `"block"` |
| `fact_checker.wikipedia_check` | `bool` | `true` | Verify claims against Wikipedia |
| `fact_checker.web_search_check` | `bool` | `false` | Verify claims via web search |
| `fact_checker.min_claim_length` | `int` | `10` | Minimum claim character length |
| `fact_checker.wikipedia_timeout` | `float` | `5.0` | Timeout per Wikipedia API call (seconds) |
| `fact_checker.max_cache_size` | `int` | `100` | Max cached fact-check entries |

### 11. `logging`, `paths`, `context_limits`, `ui`

| Section / Key | Type | Default | Description |
|---------------|------|---------|-------------|
| `logging.level` | `string` | `"INFO"` | Log level of the CLI (`DEBUG`, `INFO`, `WARNING`, `ERROR`) |
| `logging.file` | `string` | `"logs/app.log"` | Log path of the CLI. The API does not read `logging.level` and `logging.file`; its default is `logs/app.log` at `INFO` |
| `logging.format` | `string` | `"json"` | **Not used.** The log file is always JSON |
| `paths.cache_dir` | `string` | `"data/cache"` | Web/response cache directory |
| `paths.embeddings_dir` | `string` | `"data/embeddings"` | SQLite vector index and verified model cache directory |
| `paths.session_file` | `string` | `"data/session.json"` | CLI session file |
| `paths.sessions_dir` | `string` | not set (`"data/sessions"`) | API sessions, one per user |
| `paths.logs_dir` | `string` | `"logs"` | Created at startup. The log file itself is set by `logging.file` |
| `context_limits.small` / `medium` / `large` / `xlarge` / `max_storage` | `int` | `1500` / `2500` / `3500` / `5000` / `3000` | Context budgets in tokens: normal answers / one loaded page / comparing pages / several pages. `small` also limits stored history excerpts, and `max_storage` limits stored page text, both in characters |
| `ui.show_adaptive_report` | `bool` | `true` | Display the Adaptive Intelligence Report panel in the CLI |

`paths.session_file` must be a regular file. Saves and deletions are coordinated through a neighboring `.lock` file. If another instance changes the session, copy any unsaved answers before running `/load`. If another instance deleted the file, `/clear` resets the local conversation and cache so you can start again. Check `memory.auto_clear_on_clear` first.

---

## Environment Variables (`.env`) Reference

Variables set in the process environment take precedence over `.env`.

| Group | Variable | Description |
|-------|----------|-------------|
| **Search** | `BRAVE_API_KEY`, `SERPER_API_KEY` | Keys for the fallback search providers. While one is set, searches run sequentially |
| **Search** | `SEARXNG_URL` | Address of a SearXNG instance: HTTPS, or HTTP in the local network |
| **Search** | `SEARXNG_USES_TOR` | `true` confirms that the local instance itself sends its requests through Tor. Needed in Tor mode |
| **OSINT** | `HIBP_API_KEY`, `LEAKCHECK_API_KEY`, `DEHASHED_USERNAME`, `DEHASHED_API_KEY`, `SNUSBASE_API_KEY`, `GITHUB_TOKEN` | Credentials for breach and leak sources. HIBP, Snusbase and GitHub are skipped without them |
| **LinkedIn** | `LINKEDIN_EMAIL`, `LINKEDIN_PASSWORD` | Optional LinkedIn API login (`uv sync --extra linkedin`, Python 3.12+) |
| **Cloud LLMs** | `OPENAI_API_KEY`, `ANTHROPIC_API_KEY`, `GROQ_API_KEY` | Key of the selected cloud provider |
| **Proxy** | `HTTP_PROXY`, `HTTPS_PROXY`, `ALL_PROXY`, `NO_PROXY` | Outbound proxy. Tor mode replaces these values while it is active |
| **Tor** | `TOR_MODE`, `TOR_SOCKS_HOST`, `TOR_SOCKS_PORT` | Override the `tor` section. `1`, `true`, `yes` and `on` enable Tor mode; any other non-empty value disables it |
| **API server** | `CRAWLLAMA_HOST`, `CRAWLLAMA_PORT` | Bind address and port (default `127.0.0.1:8000`). `HOST` and `PORT` are used if these are not set |
| | `CRAWLLAMA_NO_UI` | `true` serves only the REST API, without the web UI (same as `./run_api.sh --no-ui`) |
| **API security** | `CRAWLLAMA_API_KEY` | Master API key with at least 32 characters. Without it, a temporary key is generated at each start |
| | `RATE_LIMIT_SECRET` | **Required.** The API does not start without it unless `CRAWLLAMA_DEV_MODE` is on. Changing it invalidates issued managed API keys |
| | `HMAC_KEY` | Key for private identifiers in logs. Default: the local `.encryption_key` file, created when needed |
| | `RATE_LIMIT` | Requests per minute (default `60`) |
| | `AUTH_FAILURE_LIMIT` | Failed logins per IP address and minute (default `20`) |
| | `ALLOWED_HOSTS` | Comma-separated hostnames (default `localhost,127.0.0.1`). `*` aborts the start |
| | `ALLOWED_ORIGINS` | Comma-separated CORS origins (default: localhost on ports 3000 and 8000). `*` is ignored |
| | `SECURITY_STRICT_MODE` | `true` aborts the start on security configuration errors, such as an API key that is too short |
| | `CRAWLLAMA_DEV_MODE` | `true` disables authentication and CSRF checks for loopback clients. Never use it in production; the API refuses to start with it on a non-loopback address |
| **Redis** | `REDIS_URL` | Store for rate limits, roles, CSRF tokens and API keys (default `redis://localhost:6379/0`). If Redis is unreachable at startup, local storage is used. Exception: once managed API keys were stored in Redis, they are not read from local storage |
| **Tests** | `CRAWLLAMA_TEST_TIMEOUT` | Timeout per test file in the health dashboard, in seconds |
