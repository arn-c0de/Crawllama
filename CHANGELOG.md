 **Navigation:** [README](README.md) | [Contributing](CONTRIBUTING.md) | [Security](SECURITY.md) | [Docs](docs/README.md)

---

All notable changes to this project will be documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.0.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

### Added
- **`/model [name]`** in the interactive CLI: lists installed Ollama models (active one marked) or switches to `<name>`, saves it to `config.json` and restarts the agent. Refuses models that are not installed.
- **`/` and `/help <command>`**: a bare `/` lists all commands (it used to send an empty query to the agent); `/help model` describes one command. Tab completion shows each command's description.
- **Slash-command completion and hints**: Tab completes `/commands` (built-ins and plugins, prompt_toolkit and readline); an unknown single-word command such as `/hlep` suggests the closest match instead of being searched. `/help` and the banner list `/status`, `/model`, `/memory-clear` and `/export-memory`.
- **`--stop`**: `crawllama --stop` unloads the configured Ollama model from RAM/VRAM right away instead of waiting for `llm.keep_alive` (default 10 minutes). Ollama keeps running. Reports when the model is not loaded or Ollama is unreachable (exit code 1); respects `--model`.
- **Ollama URL at startup**: when Ollama is unreachable, the new `url` option asks for another server address (other host, port, Docker, WSL), tests it and can save it. Only `llm.base_url` is written to `config.json`.
- **Tor mode** (#42): optional global toggle (`TOR_MODE=1` or `"tor"` section in `config.json`) that routes all outbound web fetching — crawler, web/news search, OSINT lookups, robots.txt checks and cloud LLM calls — through a Tor SOCKS5 proxy (default `socks5h://127.0.0.1:9050`, host/port configurable). The Tor circuit is verified on startup via `check.torproject.org` and the application fails fast when Tor is unreachable. Hostnames resolve at the Tor exit (remote DNS) and local DNS lookups are skipped while active, preventing DNS leaks; loopback/LAN targets (e.g. local Ollama) stay direct. With Tor mode off, behavior is unchanged.
- **Arena answer A/B** — measure how agent *answers* change after a code, prompt or model change:
  - `live_agent` driver: runs the production agents with the profile's real model and routes queries exactly like the CLI (OSINT bypass, Adaptive System with escalation). Session, memory store and embeddings are isolated per scenario; cache is off; `config.json` is read, never written.
  - `answers` suite: 12 real questions (knowledge, reasoning, hallucination traps, web/wiki, multi-hop, analysis, code, search operators, IP OSINT) with case-insensitive keyword groups, forbidden strings and reference answers. Live and stochastic — not for CI.
  - `arena judge --before <run> --after <run>`: blind A/B + B/A pairwise preference and reference-based pointwise scores from an OpenAI-compatible judge (default: local B1G server), win/tie/loss, paired bootstrap CI and a `--gate` for regressions. Judges stored runs, so the agent model and the judge never share the GPU.
  - Judge prompt `v2`: pointwise rubric scores correctness first and caps fabricated content at 0.2. Regression gate needs a net loss of `--min-margin` (default 2) - an A/A run showed single flips on live-web scenarios.
  - Profiles now reach drivers (`DriverContext.profile`); new `ollama-qwen3-4b` profile; `ollama-llama31-8b` uses `num_ctx` 16384 / `max_tokens` 4096.
- **Autonomous eval loop** (`arena eval`): run a live suite → compare with the stored baseline → frontier judge (Claude) → per-area report → optional `--promote`/`--gate`. Docs: `docs/guides/ARENA.md` §2b.
  - Judge backends `claude-cli` (default; `claude -p` with the Claude Code login, no tools/MCP/session) and `anthropic` (Messages API), plus an on-disk judge cache, parallel judge calls and cost/call counters. Answers are redacted (emails, international phones, secret tokens) before going to a cloud judge.
  - Judge rubric `v3`: correctness, completeness, sources, tool use and language scored separately and weighted. Hallucination caps the score at 0.2. The judge sees the reference answer and the tool trace.
  - Tool trace: `tool.started` / `tool.selected` events for web search, page read, wiki, RAG and every OSINT module. New scenario gates `expect.tools` (`must_use`, `any_of`, `must_not_use`, `none`, `max_calls`).
  - `answers-full` suite (76 questions in 18 areas) and `answers-quick` (one per area), generated from `arena/scenarios/build_answers_full.py`. OSINT cases use placeholder data only.
  - New drivers `live_session` (multi-turn through one session) and `live_api` (REST API in-process).
  - New commands `arena baseline`, `arena evals` (score history) and `arena tune` (rank profiles by judge score per area). `./full-screening.sh --eval` adds the eval as a regression gate.

### Changed
- **Less waiting and repeated work:**
  - Stalled DNS lookups no longer report healthy hosts as blocked: URL checks wait up to 6 s instead of 2 s, and stalled lookups no longer hold up others. Email and domain lookups ask again after 2 s, so one lost DNS packet no longer fails them, and mail servers are checked in parallel.
  - The local breach index finds an address even when more than 20 similar addresses or repeated entries match first, and reports every list that contains it. Scanning text lists is several times faster.
  - Phone searches use the common spellings of a number (`030 90120000`, `+49 30 90120000`, `+493090120000`) in a fixed order. Before, three random variants were searched, some with a wrongly split area code. Lower-case region codes are accepted.
  - Company reports name an official domain only if it contains the company name, and prefer the main site (`siemens.com`) to subdomains. Before, a news site could be reported as the company's domain. Words such as "define" or "factory" no longer count as risk (`fine`) or leadership (`CTO`) hits.
  - Reading a page loads its contact page and legal notice first. Before, anchors and duplicate links could use up the three pages it loads. Phone numbers and email addresses keep their page order; before, a random selection was shown. Links to the same site with and without `www.` both count.
  - German answers that only report a failure ("Leider konnte ich ...") get a low confidence like English ones, so adaptive mode tries a stronger strategy.
  - Breach reports no longer show CLEAN when some sources did not answer: they name those sources and report "no hits, but incomplete". Such a check also no longer replaces a stored COMPROMISED result.
  - `email:a@x.com, b@y.com` and several numbers after `phone:` are all analyzed, not only the first. Each one counts towards the hourly limit.
  - Username checks probe up to 5 platforms in parallel; breach sources are queried in parallel. Requests to one platform or source stay sequential, and results keep their order.
  - Company discovery, phone mentions, `site:` follow-up searches and DNS lookups run in parallel (at most 3 searches or 4 DNS lookups). Company searches stay sequential when a Brave or Serper key is set, because those providers limit the request rate.
  - `read_page` parses each page once instead of four times. A malformed link no longer discards the whole page.
  - Cache writes no longer scan the whole cache directory. Usage is measured again after 60 s, after writing 5 % of the quota, or when the limit is reached; eviction then frees space down to 90 %. Several processes sharing a cache can exceed the limit briefly.
  - The CLI loads LangChain only when the agent's tools are built.
- Claude 5 models (Opus, Sonnet, Haiku, Fable, Mythos) use their 1M-token context window instead of the 200K fallback, and requests no longer send `temperature` to Claude models that reject it (HTTP 400). Unknown Claude models are treated the same way.
- Claude 5 models reason before answering, and that counts against `max_tokens`. Internal decisions (routing, tool choice, search terms) now run with low effort and the full token budget instead of 8-200 tokens, and an answer whose budget was used up by reasoning is requested once more with a larger one.
- The Wikipedia fact check caches every page it compared, not only matching ones, finds search terms with umlauts and accents, and picks the same terms on every run.
- The hallucination detector no longer splits sentences at decimal points, so "3.7 million" stays one claim.
- The hallucination detector no longer reports phrases such as "not the" as contradictions, and "5%" or "$10" no longer counts as supported by "15%" or "$100".
- Contact details of a page keep their order, and a phone number is listed once instead of also as fragments.
- One GPU value that nvidia-smi does not report no longer hides all GPUs in the health dashboard.
- Phone numbers on a page keep an area code in front of a slash ("0201/1234567"). Removed the unused `extract_text_from_pdf`.
- Role lists and RBAC statistics read Redis in batches instead of once per role.
- Username checks use the crawler's robots.txt rules: a platform whose `robots.txt` cannot be fetched (network error, 5xx) is skipped for an hour instead of being queried. A missing file (404) still allows access.
- The phone lookup tables (`phonenumbers` geocoder and carrier) load with the first phone analysis instead of at startup.
- Removed modules without any caller: `core/lazy_loader.py` (deprecated, use `core.unified_loader`), `core/registry.py` and the alias `core/plugin_verification.py` (use `core.plugins.verification`).
- The agent, memory, OSINT and health packages load public exports on demand. The agent initializes optional analyzers only after the query passes compliance checks.
- CLI configuration, Ollama commands and startup checks now live in separate modules. Agent, tool and API memory operations share one category list and keep their existing permissions.
- First-time installation docs: `INSTALLATION.md` is now the single complete guide (Ollama install and service check, setup prompts, verification, `llm.base_url` for remote/Docker/WSL, model choice with RAM needs, web search and RAG, troubleshooting). `QUICKSTART.md` became "First Steps" and documents picking search results by number (`source 2`, `sources 1-3`, `compare source 1 and 2`).
- Ollama unavailable at startup: pressing Enter now exits instead of starting the cloud provider setup.
- `/settings` no longer asks for `rag.embedding_model`; the setting is unused (RAG uses ChromaDB's built-in `all-MiniLM-L6-v2`) and is documented as such.
- Replaced the vulnerable `orjson` dependency with `meteorjson` for ChromaDB, LangSmith and LangGraph SDK (#168–#170). Use uv 0.9.8 or newer and run `uv sync` with your usual extras to update existing installations.
- GitHub workflows reference every action by full commit SHA instead of a movable version tag (`actions/checkout`, `actions/configure-pages`, `actions/jekyll-build-pages`, `actions/upload-pages-artifact`, `actions/deploy-pages`, `astral-sh/setup-uv`); the versions are the ones the tags pointed to, so the runs do not change.
- **Refactoring pass** (no intended behavior change unless listed): duplicated logic moved into shared helpers and magic numbers into named constants across agent core, OSINT, tools/utils, core services, API, CLI and arena.
  - New shared helpers: `utils/units.py` (`mb_to_bytes`, `bytes_to_mb`), `cli/providers.py` (`PROVIDERS` registry used by setup and `/settings`), `core/osint/_common.py` (`classify_severity`, `section_header`, `EMAIL_SYNTAX_RE`), `core.agent.constants.is_result_reference` (CLI, API and agent), `arena.statistics.mean`, `HallucinationResult.disabled()`, `DEFAULT_OLLAMA_BASE_URL` / `DEFAULT_OLLAMA_MODEL` in `core/model_registry.py`.
  - `utils.safe_fetch.ResponseTooLargeError` (a `ValueError`) replaces matching on the error text for oversized responses.
  - `OllamaClient` now honors `max_retries`, `retry_min_wait` and `retry_max_wait` (they were ignored; the effective defaults of 3 attempts and 2-10 s stay the same, so the `retry_min_wait` default is now 2).
  - `UnifiedLoader.get_tool` raises `ValueError` for a tool config with neither `class` nor `func` instead of returning `None`.
  - `AsyncFetcher` error results now always include `headers` (empty dict).
  - `/settings` shows the same provider descriptions as the startup setup.
  - `scripts/cleanup_memory.py` and `scripts/debug_ddgs.py` no longer run on import.

- **Refactoring pass, round 2** (output, stored formats, API and CLI surface unchanged): long functions split and repeated blocks moved into helpers or lookup tables in `core/health/`, `arena/`, the OSINT modules, `core/agent/`, `api/`, `cli/` and `scripts/`.
  - Notable helpers: `arena.compare.compare_stored_runs`, shared JSONL read/write in `arena/store.py`, `ComponentHealth` result factory in `core/health/component_checker.py`, `cli.providers.configured_provider`, `_bad_request` in `api/validation.py`.
  - Health widgets import the theme relatively (`from ..theme import ...`); importing them as a package no longer puts `core/health` on `sys.path`.
  - `scripts/check_issues.py` no longer runs on import and lists an error finding without a location instead of crashing.
- **Refactoring pass, round 3** (output, stored formats, API and CLI surface unchanged): more shared helpers and single definitions instead of copies.
  - New shared modules: `utils/content_sanitizer.py` (crawled-content sanitizers, moved out of `tools/page_reader.py`, which re-exports them), `core/agent/intents.py`, `core/plugins/lifecycle.py` (plugin startup/shutdown for API and CLI), `core/health/palette.py`.
  - New shared helpers: `unique_by_url`, `keyword_regex`, `truncate_at_word`, `chmod_quietly`/`create_owner_only`, `security_store_errors`, `create_budgeted_llm_client`, `default_response_reserve`, route guard sets (`ADMIN_WRITE`, `USER_WRITE`, ...) and `DEFAULT_REGION`/`DEFAULT_RANKING_PROFILE`/`DEFAULT_USER_AGENT`.
  - OSINT breach sources share the request, failure guard and result factory; arena shares the secure-write primitive, judge retry loop and run labels; health singletons use `lazy_singleton`.
  - Removed code without any caller, e.g. `utils/resource_monitor.py`, `web_search_news`, `wiki_search`, `safe_post`, deprecated `text_cleaner` wrappers and the unused loader shims in `core/unified_loader.py`.

### Removed
- `utils/cli_helper.py`: not imported anywhere.
### Fixed
- URL matching and memory query detection avoid backtracking on repeated URL prefixes and long whitespace runs (#733).
- Company reports and numbered follow-ups use the same visible sources. Empty operator and phone searches clear previous results and cached pages.
- Cached answers are scoped to the running provider and model. A pending settings edit leaves that identity intact until the client restarts.
- Standard and multi-hop web searches read the same current options. Empty or fully filtered Brave results now fall through to Serper.
- The CLI detects conflicting additions to the settings file and keeps search settings in sync across tools after a save.
- The web console confirms memory changes only when the API reports success. The agent handles unsupported individual note and domain deletions locally.
- `core.health.create_monitored_rag` and `create_monitored_llm_client` imported classes that do not exist (`tools.rag.RAG`, `core.llm_client.LLMClient`) and raised `ImportError`. They now build a `RAGManager` (wrapping `search`) and the configured LLM client from `config.json`.
- Health dashboard: the current-test label turned near-black on the dark background after a reset; it now returns to the normal text color.
- `scripts/extract_all_functions.py` writes the current date instead of a fixed one and also scans `api/`, `cli/` and `arena/`.
- `--clear-cache` crashed with a `TypeError` before clearing anything; it now clears the configured cache directory.
- Live arena drivers swap the process-wide `MemoryStore` for one in the scenario workdir; OSINT lookups and `remember` previously wrote to the real `data/memory.json` during arena runs.

### Planned
- GUI with Streamlit/Gradio
- GraphQL API
- Redis cache for production
- Voice interface

---

## [1.4.12] — 2026-10-26

> **Logic-fix & refactor release.** A codebase-wide review for logic errors, followed by fixes, deduplication into shared helpers and API modernization.

### Fixed

- **Managed API keys** now act for the principal they were issued to. Roles, key listing and revocation follow the owner, so a managed key can list and revoke its owner's keys.
- **Middleware order:** 429 and CSRF 403 responses are now audited and carry the security and CORS headers.
- **Redis rate limiter:** the token-bucket update is atomic (WATCH/MULTI), so concurrent requests can no longer overspend.
- **OSINT batches:** the first e-mail address or phone number is no longer analyzed twice, and both batch types share one batch loop.
- **API sessions per user:** every API principal now has its own conversation session (history, search results, loaded pages). Clients can no longer see or continue each other's results, and follow-up answers are no longer shared through the response cache.
- **Third review round:**
  - **OSINT:**
    - `username:` queries are routed to social intelligence again.
    - A single plain word no longer starts a scan across 12 platforms.
    - The compliance blacklist matches whole words, so "Spyder" and "hackathon" are no longer blocked.
    - Company intent is no longer triggered by words like "ab", "se" or "spa".
    - File names are no longer taken as domains, and short subdomains no longer count as company matches.
  - **Utilities:**
    - Cache writes are atomic in the async path too.
    - Tor mode can be activated twice and still restores the original environment.
    - API keys saved through SecureConfig take effect immediately.
    - Wikipedia summaries come from the page that was actually found.
  - **Deduplication:** one shared query validator, shared CLI routing, an alert-rule base class, one OSINT compliance helper and one Tor-guarded reverse-DNS helper.
- **Second review round:**
  - **Agent and routing:** "ergebnis 2" is recognized as a result reference again, a normal question such as "connection between Einstein and Bohr" no longer triggers a connection analysis, an adaptive escalation really uses tools now (separate caches), the hop limits are applied, and the complexity heuristics match whole words only.
  - **LLM client:** one retry layer instead of up to 27 connection attempts, a cheap health ping, rate limiting for streaming, and context windows chosen by the longest model prefix.
  - **API:**
    - GET /config no longer leaks secrets from lists or credentials in URLs, and `max_tokens` is no longer hidden.
    - PATCH /config refuses to overwrite a `config.json` that failed to load and checks value types.
    - One shared memory store for the whole process.
    - Access to the shared agent session is serialized.
  - **Crawler:** a missing robots.txt (404) no longer blocks the whole site, and rate limiting per domain no longer stalls other domains.
  - **OSINT sources:**
    - Failed sources are reported instead of counting as "not pwned".
    - DeHashed no longer reports a breach when there are 0 hits.
    - Local breach files match the email exactly.
    - HIBP encodes the email correctly in the URL path.
    - Audit hashes are keyed with a secret (HMAC).
  - **Plugins:** the code that runs is exactly the file whose SHA-256 was checked. A plugin is only cached after its initialization succeeded.
  - **Other:**
    - The cache commands clear the configured cache.
    - Prompt-injection detection catches common filler-word variants.
    - Proxy and NO_PROXY checks are fixed.
    - RAG no longer switches itself off permanently.
    - `forget domain:` and `forget note:` work.
    - Arena run deletion and dataset redaction are hardened.
    - The /settings restart uses the same config path as startup.
    - The health dashboard counts errors and timeouts as failures.
- **Security / API:** write endpoints for memory, session and cache now require the `user` role and `GET /config` requires `admin`, matching `ENDPOINT_PERMISSIONS`. The performance tracker and adaptive processor are now stored on the runtime, so `/query-adaptive` stops returning 503. `forget` with a value but no category returns 400 instead of 500. Notes can be stored through `/memory/remember`. A non-ASCII API-key header no longer causes a 500.
- **safe_fetch:** the original error is re-raised after retries, so the typed handlers and the circuit breaker run again. 4xx responses are not retried and no longer block the whole domain. Redirect targets are checked against the blacklist and robots.txt. Credential headers are dropped when a redirect goes to a different host. Fixed the redirect off-by-one and the consecutive-failure counting.
- **Domain blacklist:** patterns loaded from a file are compiled. Matching uses the hostname, so a port or a trailing dot no longer bypasses it.
- **Memory store:** a corrupt `memory.json` is moved to `*.corrupt` instead of being overwritten with empty data. Entry counts no longer include timestamp strings. Notes render correctly. A merge import deduplicates entries within the imported file. The page cache keeps its integer keys after a session reload.
- **OSINT:**
  - Query parser: phone numbers no longer swallow the operators after them, notes keep their full text, `recall` only works at the start of a query, and operators no longer match inside other words.
  - Social profiles are no longer all marked "verified".
  - IP intel: an existing session is reused instead of leaked, cloud ranges are matched by prefix, the fake "0/100" reputation is gone, and the VPN hint works.
  - Phone and email intel: the `00` dialing prefix is handled, malformed local parts are handled, the LeakCheck query is URL-encoded, and in Tor mode a domain no longer counts as existing when the DNS check was skipped.
- **Agent:**
  - Harmless questions are no longer refused as prompt injections ("coffee filter", "security news").
  - Tool use is decided from the first word of the model's answer.
  - The LangGraph confidence and quality scores are parsed correctly (`85`, `85/100`, `8.5/10`).
- **Hallucination detector:** removed contradiction patterns that matched almost every answer. Fixed patterns that could never match. Proper names are matched case-sensitively. The Wikipedia timeout now takes effect. Each config gets its own detector with deep-copied defaults.
- **Utilities:** `run_async` passes coroutine errors through unchanged and works inside a running event loop. The audit-log search returns the newest events first. `clean_html` no longer repeats nested text. ANSI sequences are fully stripped from logs. The prompt-injection filter keeps "+" in normal text such as "C++". Multi-label domains such as `www.example.com` are recognized as search candidates.

### Changed

- New shared helpers replace duplicated code:
  - `core.prompt_budget` replaces four copies of the pre-flight LLM truncation. It now counts the system prompt and keeps the trailing question.
  - `utils.redis_utils.connect_redis` replaces three copies of the Redis setup and redacts credentials in logs.
  - `api.security_config.client_ip` replaces five inline client-IP lookups.
  - `utils.secure_hash.pii_log_id`, the breach name/date helpers, the token-bucket refill, `ResultFlow._get_result` and the memory API's method resolution each replace copied code.
- Modernized APIs: explicit `X | None` parameters, no `asyncio.get_event_loop()` pattern, `asyncio.to_thread`, and `dict.get` idioms.
- Added regression tests for the fixes above.

---

## [1.4.11] — 2026-06-12

> **Refactor & code-quality release.** Large functions across the CLI, agent, FastAPI server, OSINT, RAG, memory, rate limiter and health dashboard are split into smaller focused helpers. No behaviour changes — the runtime trees are identical to 1.4.10.

### Changed

- Split oversized functions (CLI, agent, FastAPI startup/query, OSINT, hallucination detection, session manager, memory export, rate limiter, page reader, health dashboard) into smaller helpers for readability.
- Added a single shared LLM-client factory and shared OSINT report formatters to remove duplicated logic.
- Translated remaining German strings to English.
- Modernized deprecated APIs and brought the repository into full `ruff` compliance.
- Updated current model defaults and added a tests + lint GitHub Actions workflow.

### Fixed

- Deferred-lambda `NameError`, escalation clamp, and test/import hygiene issues.

---

## [1.4.10] — 2026-05-29

> **Security-hardening release.** Addresses findings from a full-surface security & code-quality audit (web/API auth, OSINT data layer, LLM/agent core, secrets/crypto, architecture). Authentication, authorization, prompt-injection handling and rate-limiting now fail securely by default.

---

### Security

#### Critical

- **Real multi-key authentication (C1).** `verify_api_key` now validates credentials against the rotation-capable `APIKeyManager` (multi-key, expiry, revocation) in addition to the bootstrap key. Previously every request authenticated against a single shared static key and all issued/rotated keys were non-functional.
- **Constant-time key comparison (H6).** The bootstrap API key is compared with `hmac.compare_digest`, removing a timing side-channel that could leak the shared secret.
- **Secure-by-default role (C5).** The default RBAC role for unmapped principals is now `READ_ONLY` (was `USER`, which granted write access). The operator's bootstrap key is explicitly elevated to `ADMIN` on startup.
- **Leaked encryption key & file permissions (C2/C3).** `.env`, `.encryption_key` and `config.json` are tightened to `0600`; `SecureConfig` and `setup.sh` now create secret files with owner-only permissions. **Action required:** the historical `.encryption_key` is still reachable in git history (commit on the `1.4.7` branch) — purge it with `git filter-repo` per `docs/security/SECRET_LEAK_RESPONSE.md` and rotate any data encrypted before the key was rotated.
- **DEV_MODE hardening (C4).** The API refuses to start outside DEV_MODE without a persistent `RATE_LIMIT_SECRET` (H9); the `/dev/api-key` endpoint is restricted to loopback clients even in DEV_MODE.

#### High

- **IDOR on API-key revocation (H5).** `DELETE /admin/api-keys/revoke/{key_id}` now verifies key ownership (or `ADMIN` role) and returns `404` for keys the caller does not own, preventing enumeration/lockout of other users' keys.
- **Rate limiter fails closed (H8).** On a Redis outage the limiter now degrades to a process-local token bucket that keeps enforcing limits, instead of allowing all requests (which turned an outage into a DoS amplifier).
- **`RATE_LIMIT_SECRET` no longer silently ephemeral (H9).** A missing secret regenerated on each restart silently invalidated stored key hashes; this is now a fatal startup error outside DEV_MODE.
- **Missing import / error-detail leak (H10).** `sanitize_exception_message` is now imported (the OSINT error handlers no longer raise `NameError`), and the global exception handler no longer returns the exception class name to clients.
- **Prompt-injection coverage for search results (H3).** Search snippets and titles now pass through the same prompt-injection filter as full page reads (they were previously only HTML-stripped) before reaching the LLM.
- **Trust-boundary markers preserved (H3).** `[EXTERNAL_WEB_CONTENT_*]` delimiters around untrusted page content are no longer stripped before generation; content is re-wrapped exactly once so the model can distinguish data from instructions.
- **Multi-hop cost bounding (H4).** `max_hops` is clamped to a hard ceiling (10) regardless of caller input, and an unparseable completion signal now fails safe toward stopping instead of consuming another search+synthesis hop.
- **PII / breach data no longer logged or stored in cleartext (H7).** HIBP responses are no longer logged with bodies; OSINT compliance audit logs store a SHA-256 hash of the query instead of the raw email/phone/IP; local-DB results mask the password portion of `email:password` lines; email/IP/phone are redacted in OSINT operational logs.
- **SSRF parity for `is_safe_url` (H3-validators).** The lightweight `is_safe_url` now delegates to the full SSRF validator, so it also blocks cloud-metadata (`169.254.169.254`), link-local, reserved, multicast and IPv6 ranges.

#### Medium / Low

- **Query parameter injection (H1).** Email/identifier values interpolated into IntelX, LeakCheck, DeHashed and HIBP URLs are now URL-encoded (via `params=`/`quote`), preventing query/path manipulation from crafted inputs.
- **FTS5 query safety (M2).** Local breach-DB lookups quote the search term as an FTS5 string literal, fixing crashes/false negatives on emails containing FTS operators.
- **Proxy credential leakage (M3).** Proxy validation errors log a redacted proxy URL and the error type instead of the raw exception text (which could contain `user:password`).
- **Hardened host/recon surface.** `0.0.0.0` removed from default trusted hosts; `testserver` is only trusted under an explicit test environment; `/security-info` now requires authentication.
- **Session state validation.** Restored session JSON is type-checked and size-capped on load to prevent state poisoning and context bloat.
- **LLM backend URL validation.** The Ollama `base_url` is validated to be an `http(s)` URL at client init.

---

### Changed

- **Non-blocking request handling.** Blocking agent/LLM calls in the async `/query`, `/query-adaptive` and OSINT endpoints are offloaded with `asyncio.to_thread`, so a single slow request no longer stalls the event loop.
- **Headless-safe health module.** `core.health` no longer imports Tkinter at package import time (lazy `HealthDashboard`/`DarkTheme`), so the API and test suite run in headless/server environments without a GUI toolkit.
- **Tooling.** Added `pyproject.toml` with `ruff` and `mypy` configuration (2026 best practices); `bandit-report.json` is no longer tracked.

---

### Fixed

- **Test isolation.** A leaked `CRAWLLAMA_DEV_MODE=true` from the integration suite previously disabled auth/CSRF/RBAC enforcement during the security tests; per-suite `conftest.py` fixtures now scope the development bypass correctly, so the security suite verifies enforcement as intended.
- Duplicate `GET /memory/stats` route definition removed.

---

### Known limitations / planned hardening

- **Full SSRF IP-pinning (H2).** Outbound fetches still re-resolve DNS at connect time (TOCTOU/DNS-rebinding window). Pinning the validated IP via a custom HTTPS adapter is planned; the existing per-redirect re-validation and metadata/private-range blocking remain in place.
- **Unified hardened HTTP client (H1).** Routing every OSINT source through a single client (size caps, redirect policy, IP-pinning) is planned; this release hardens the highest-risk call sites individually.
- **Architecture (non-security).** Splitting the `main.py`/`app.py`/`agent.py` monoliths, an `create_app()` factory with dependency injection, and typed configuration (`pydantic-settings`) are tracked as follow-up refactors.

---

## [1.4.9] — 2026-04-16

> **Company Intelligence overhaul, settings UX improvements, and two security dependency fixes.**

---

### Added

| Feature | Description |
|---|---|
| `FINANCIAL_NEWS_DOMAINS` | Curated set of financial & market news domains for richer company coverage |
| Export Report | Company OSINT results exportable as structured report via `/osint/company` |
| Business Search Query | Additional search strategy in company intel for broader entity discovery |
| Ollama Model Listing | LLM settings now lists locally available Ollama models for quick selection |

---

### Changed

- **`_extract_leadership()`** — Improved executive and leadership extraction from company pages
- **Company intelligence relevance** — Better result ranking and noise filtering
- **Session analysis persistence** — Company OSINT analysis persists across the session for follow-up queries
- **Requirements** — Bumped package versions for compatibility and security

---

### Fixed

- **Company search result format** — Corrected JSON output structure from `/osint/company`
- **Search stability** — Resolved edge cases causing failures under certain query patterns
- **CLI readline prompt wrapping** — Fixed broken prompt display caused by ANSI escape sequences

---

### Security

> Two dependency pins addressing active vulnerability alerts.

## [1.4.8] - 2026-02-12

### Added
- **Company OSINT workflow (MVP)**: Added `CompanyIntelligence` for company-focused discovery (profile, leadership, structure, risk signals) with source aggregation.
- **Natural company routing**: Queries with company intent can trigger OSINT flow without requiring explicit operators.
- **API endpoint**: Added `POST /osint/company` with optional `country`, `region`, and `language` hints.

### Changed
- **OSINT detection consistency**: Unified CLI OSINT detection to include advanced operators and company intent checks.
- **Rate limiting**: Added dedicated rate limit configuration for `/osint/company` (aligned with OSINT limits).
- **Search query extraction**: Added heuristic extraction for explicit web-search intents (e.g. "suche nach ...") and normalization safeguards to reduce malformed search terms.
- **Search ranking behavior**: Added domain-aware supplemental lookup (`site:<domain>`) and domain-match promotion so primary websites appear in top source references.
- **Model context handling**: Added `gpt-oss` context-window registry entry and model-aware token capping to prevent overly aggressive prompt truncation.

### Fixed
- **Company intent false positives**: Tightened detection rules to avoid routing generic non-company questions into OSINT.
- **Input hardening**: Added strict validation/sanitization for company endpoint hints (`country`, `region`, `language`).
- **Query robustness**: Improved company name extraction and search-term escaping for safer query construction.
- **Test reliability**: Prevented integration test fixture side effects by restoring FastAPI lifecycle hooks after tests.
- **Git hygiene**: Ignored `data/.cli_history` to prevent accidental commits of local CLI history.
- **Context budget collapse**: Prevented `prompt_budget=0` scenarios caused by unsafe response token reservation versus model window.
- **Direct LLM fallback stability**: Hardened `_query_direct` handling for empty-string LLM responses to avoid retry/error loops.

## [1.4.7-part3] - 2026-02-12

### Added
- **Model context registry**: Centralized model window lookup with provider fallbacks.
- **Context budget manager**: Token budgeting with response reservation and prioritized context sections.
- **CLI line editing**: Arrow-key navigation and persistent history via `prompt_toolkit`/`readline`.
- **Plugin security**: Allowlist + mandatory `sha256` verification for plugin loading.

### Changed
- **SearchAgent context**: Prioritized conversation context to prevent overflow and preserve relevance.
- **LangGraph agent**: Model-aware context budgeting with token-based truncation.
- **Web fetching**: Config-driven SafeFetcher (allowlist, robots, rate limits, user agent) and stricter robots fallback.
- **Search logging**: Sanitized query logging to reduce sensitive data exposure.

### Fixed
- **Context overflow**: Pre-flight truncation and reserved response budget across LLM clients.
- **Cache eviction**: Loaded page cache now evicts by age using `cached_at` metadata.

### Documentation
- **Plugin tutorial**: Added mandatory allowlist + sha256 steps and examples.

## [1.4.7-part2] - 2026-02-10

### Refactored
- **Modular memory store**: Split monolithic `core/memory_store.py` (1,094 lines) into `core/memory/` package with 9 modules (constants, persistence, quotas, sanitization, operations, breach, export, store). Follows existing `core/health/` and `core/osint/` patterns. Backward-compatible shim keeps all existing imports working.
- **Async web fetching hardening**: `AsyncFetcher` now defaults to `SafeFetcher` to inherit SSRF protection, blacklist/robots checks, rate limiting, and size limits. Redirects are disabled by default.
- **SearchAgent modularization**: Refactored `core/agent.py` into `core/agent/` package with `constants.py`, `session.py`, `tools_flow.py`, and `osint_flow.py` while preserving `SearchAgent` API.

### Fixed
- **`export_memory_snapshot` crash**: Called non-existent `self.get_stats()` — fixed to `self.get_summary()`
- **`memory_store.get_all()` missing**: Added `get_all()` method returning full data dict (used by API endpoints)
- **`memory.remember_note()` missing**: Fixed call in `core/agent.py` to use existing `add_note()`, added `metadata` parameter
- **Redact sensitive info from logs**: Sanitize PII in log output (CodeQL findings)
- **Proxy credential logging**: Redact credentials from proxy URL logs
- **Safe fetch response handling**: Ensure responses are closed reliably and handle missing responses defensively
- **Text extractor limits**: Add size/page limits to PDF/DOCX extraction to prevent memory spikes
- **Agent import compatibility**: `core.agent` now re-exports `OllamaClient` for test and integration compatibility

### Security
- **Websearch escalation fix**: Prevent unauthorized escalation in web search module
- **Modular breach detection architecture** (#22): Restructured breach detection into composable modules
- **Robots.txt fetch hardening**: Add SSRF validation and timeouts when fetching `robots.txt`
- **Redirect control**: Allow redirect handling to be explicitly disabled in `SafeFetcher` and `AsyncFetcher`
- **Allowlist boundary check**: Harden hostname allowlist matching to prevent suffix bypass
- **DNS resolution timeout**: Prevent hangs during SSRF hostname validation
- **Blacklist regex safety**: Skip potentially unsafe user-supplied blacklist patterns
- **Search input validation**: Validate/sanitize parallel search queries to reduce injection and abuse risks

## [1.4.7] - 2026-02-07

### Dependency updates
- **Remove heavy embedding dependency**: Removed `sentence-transformers` from core `requirements.txt` to avoid pulling PyTorch and ~12 NVIDIA/CUDA packages — saves approximately **3–4 GB** of downloads and disk space. ChromaDB supplies an ONNX-based embedding model (~17 MB via `onnxruntime`) which is sufficient for RAG workflows (see `tools/rag.py`). Leftover `sentence-transformers` entries were also removed from `requirements_temp.txt` where present.

- **Move langchain & langgraph to CORE**: `langchain`, `langchain-core`, `langchain-community`, and `langgraph` were moved into the CORE section of `requirements.txt` because these packages are required by `tools/tool_registry.py` and `core/langgraph_agent.py` at startup regardless of LLM provider. This prevents crashes when only the OpenAI provider is selected and makes the setup process consistent across providers. If you've already run `./setup.sh`, re-run it to install the moved packages; otherwise the next setup will include them. This change should make the setup experience faster and more robust for all users.

### Security Issue Fixes
- **Pinned protobuf**: Added `protobuf>=6.33.5` to the security overrides section. This pins the transitive dependency (pulled in by `chromadb`) to the patched version that fixes the ParseDict() recursion depth bypass (CVE-2026-0994, Dependabot alert #37).

### Optional LinkedIn API Integration (#19)
- **LinkedIn API as Optional Dependency**: Added `linkedin-api` as a truly optional package that enriches LinkedIn OSINT lookups without breaking core dependencies (ddgs, etc.)
- **Graceful Fallback**: Web scraping remains the default for LinkedIn profile detection; LinkedIn API is only used when `linkedin-api` is installed and credentials are configured
- **New Module**: `core/osint/linkedin_api_intel.py` with try/except import pattern (follows existing ChromaDB pattern in `tools/rag.py`)
- **Setup Scripts Updated**: `setup.sh` and `setup.bat` now offer interactive prompt for optional LinkedIn API installation
- **Requirements Updated**: New `OSINT_LINKEDIN_API` commented section in `requirements.txt` with `linkedin-api==2.3.1` and `lxml==5.3.0`
- **Documentation**: Updated `SOCIAL_INTELLIGENCE.md` with LinkedIn API setup, security warnings, and ToS implications
- **Tests**: Added `tests/osint/test_linkedin_optional.py` covering availability checks, graceful degradation, mocked API integration, and social_intel.py integration

## [1.4.6] - 2025-11-03
### Prevent Prompt-Injection / Tests
- **Fixed Working Prompt Injects** 
- Implemented **Blacklist** in agent.py

## [1.4.5] - 2025-10-29
### Cloud LLM Integration & Provider-Based Configuration
- **Cloud LLM Support:** Full integration of OpenAI (GPT-4, GPT-4o-mini), Anthropic (Claude 3), and Groq alongside local Ollama models
- **Smart Token Limit Adjustment:** Automatically adjusts limits based on LLM provider
 - **Local Models (Ollama):** High limits (16,000 tokens, NO truncation, full context)
 - **Cloud APIs (OpenAI/Anthropic/Groq):** Ultra-conservative limits optimized for gpt-4o-mini
 - Output: 2,048 tokens (max_tokens)
 - Input: ~6,000 chars context (~1,500 tokens)
 - Total: Fits within gpt-4o-mini's 8,192 token limit
 - Context limits automatically scaled: Local (4k-12k) vs Cloud (1.5k-5k)
 - MultiHop agent intelligently truncates collected web content for cloud APIs (both analyze and synthesize steps)
 - No manual configuration needed - just change the provider setting
 - Prevents "context_length_exceeded" and "rate_limit_exceeded" errors
 - Config file is now auto-generated from config.json.example during setup.
 - **Enhanced Startup Behavior**: Application now continues when Ollama is unavailable instead of closing
 - **Interactive Provider Setup**: Direct LLM provider configuration dialog on startup when Ollama is not
 accessible
 - **Improved Error Handling**: Reduced retry spam and cleaner error messages for connection failures
 - **Streamlined Configuration**: Quick provider and model selection (OpenAI, Anthropic, Groq) without full
 settings menu
 - **Localization**: Translated remaining German UI text to English
 - **Better User Guidance**: Clear instructions for switching between local and cloud providers with API key 
 - **Setup**: Added selectable feature installation; core packages always installed, optional features can be chosen during setup
- **Improved phone intelligence**: Auto-detection for 11 countries (DE, GB, US, PL,
 FR, IT, ES, AT, CH, NL, BE), flexible phone: operator (with/without quotes),
 intelligent AI-powered query suggestions based on phone analysis, normalized
 phone storage to prevent duplicates.

## [1.4.4] - 2025-10-28

### Adaptive Agent Hopping System

#### New Features
- ** Automatic Complexity Detection** - Multi-factor query analysis
 - LLM-based semantic classification (LOW/MID/HIGH)
 - Query length heuristics (< 50 / 50-150 / > 150 chars)
 - Multi-part question detection ("compare", "versus", "and")
 - Temporal/sequential indicators ("then", "first", "steps")
 - Fallback to heuristics when LLM fails
- ** Intelligent Agent Selection** - Optimal agent routing
 - LOW: SearchAgent without tools (context-only, fastest)
 - MID: SearchAgent with web search tools (standard queries)
 - HIGH: MultiHopReasoningAgent with 1-5 hops (complex analysis)
- ** Confidence-Based Escalation** - Automatic quality improvement
 - Escalates LOW → MID → HIGH when confidence < 0.5
 - Maximum 2 escalation attempts per query
 - Detailed escalation history in response metadata
 - Configurable confidence thresholds (default: 0.5/0.7/0.85)
- ** Resource-Based Adaptation** - Dynamic performance tuning
 - CPU monitoring with 80% threshold
 - Memory monitoring with 85% threshold
 - Automatic complexity downgrade under high load
 - Degraded mode: max_hops reduced from 5 to 2
- ** Force Complexity Override** - Manual control for edge cases
 - API parameter: `force_complexity` ("low"/"mid"/"high")
 - Bypasses automatic detection when needed
 - Useful for testing and specific use cases
- ** Comprehensive Metrics** - Full transparency
 - Strategy reasoning (why agent was selected)
 - Complexity analysis metadata
 - Resource constraint status
 - Escalation history with confidence scores
 - Elapsed time tracking

#### Bug Fixes & Improvements

** Cloud LLM Provider Support:**
 - Full integration of cloud LLM providers (OpenAI, Anthropic, Groq) alongside local Ollama models
 - Added `get_llm_client()` factory function for unified client creation
 - Smart provider detection in startup checks (validates API keys for cloud providers instead of Ollama connection)
 - Updated LLM client initialization in both main and reload sequences to support cloud providers
 - Added GPT-4o-mini to OpenAI model suggestions in settings
 - Comprehensive unit tests with conditional skipping for optional packages

** Complete English Localization:**
 - Translated all UI text from German to English
 - Settings dialog, prompts, and error messages now fully in English
 - Command-line help and arguments translated
 - Improved consistency across all user-facing text

**Available Clear Commands:**

Users now have these options:
- `clear` - Reset session (history + cache, optionally memory if configured)
- `clear-cache` - Clear cache only
- `clear-memory` - Clear memory store only
- `clear-all` - Clear everything (session + cache + memory) **NEW**

The `clear-all` command is useful for completely resetting the application state, regardless of the `auto_clear_on_clear` configuration setting.

- **Console Output Compatibility (Windows):**
 - Replaced all Unicode symbols (, , etc.) in CLI output with ASCII alternatives for full Windows compatibility.
 - Forced UTF-8 encoding for stdout and stderr on Windows to prevent encoding errors.

- **Agent System Refactoring:**
 - All CLI queries now routed through `AdaptiveQueryProcessor` for consistent agent selection and escalation.
 - Legacy direct `agent.query()` calls removed from CLI; retained only for internal use by adaptive system.

- **MultiHopReasoningAgent Tool Parameter Bug:**
 - Fixed error in `MultiHopReasoningAgent` where `ToolRegistry._web_search_wrapper()` was called with an invalid `max_results` parameter.
 - Updated tool invocation logic to match expected interface.

**Memory Store Logging:**
 Reduced excessive logging by changing memory load/save log level from INFO to DEBUG.
 Improved log clarity and reduced console spam.

**UI Settings for Adaptive Intelligence Report:**
 - Added a settings menu option to toggle the Adaptive Intelligence Report display in both interactive and direct query modes.
 - New `ui` category in the settings editor allows users to enable/disable the report via the config file (`config.json`).
 - The settings viewer now shows the current state of "Show Adaptive Report".
 - Report display is conditionally wrapped based on the config setting, including both detailed and brief metadata outputs.
 - Users can toggle the report by editing settings in interactive mode, selecting the `ui` category, and saving changes.
 - Requires agent restart to apply changes.

**Testing & Validation:**
 Verified correct agent selection and complexity detection for both simple and complex queries.
 Confirmed robust output and no encoding errors across platforms.

#### Testing
**tests/unit/test_adaptive_hops.py** (600+ lines)
 30 unit test cases
 Tests for complexity analysis
 Resource constraint handling
 Strategy decisions
 Escalation logic
 Edge cases
**tests/integration/test_adaptive_integration.py** (500+ lines)
 Integration test suite
 End-to-end scenarios
 Mock agent testing
 Escalation flow validation

#### Technical Details
Zero dependencies added (uses existing infrastructure)
Fully backward compatible (opt-in via new endpoint)
Integrates with existing SystemMonitor and PerformanceTracker
Supports both SearchAgent and MultiHopReasoningAgent
Comprehensive logging at all decision points
Thread-safe and production-ready

#### Performance Impact
LOW complexity: ~0.5-1s (no tools)
MID complexity: ~2-3s (web search)
HIGH complexity: ~10-15s (multi-hop reasoning)
Escalation overhead: +0.2s per attempt

#### Configuration Options
```python
AdaptiveConfig(
 enable_resource_monitoring=True,
 enable_confidence_escalation=True,
 cpu_threshold_high=80.0,
 memory_threshold_high=85.0,
 confidence_low=0.5,
 max_hops_low=0,
 max_hops_mid=1,
 max_hops_high=5,
 fallback_on_resource_constraint=True,
 degraded_mode_max_hops=2
)
```
 - Commented integration steps
 - Configuration examples

#### Testing
- **tests/unit/test_adaptive_hops.py** (600+ lines)
 - 30 unit test cases
 - Tests for complexity analysis
 - Resource constraint handling
 - Strategy decisions
 - Escalation logic
 - Edge cases
- **tests/integration/test_adaptive_integration.py** (500+ lines)
 - Integration test suite
 - End-to-end scenarios
 - Mock agent testing
 - Escalation flow validation

#### Technical Details
- Zero dependencies added (uses existing infrastructure)
- Fully backward compatible (opt-in via new endpoint)
- Integrates with existing SystemMonitor and PerformanceTracker
- Supports both SearchAgent and MultiHopReasoningAgent
- Comprehensive logging at all decision points
- Thread-safe and production-ready

#### Performance Impact
- LOW complexity: ~0.5-1s (no tools)
- MID complexity: ~2-3s (web search)
- HIGH complexity: ~10-15s (multi-hop reasoning)
- Escalation overhead: +0.2s per attempt

#### Configuration Options
```python
AdaptiveConfig(
 enable_resource_monitoring=True,
 enable_confidence_escalation=True,
 cpu_threshold_high=80.0,
 memory_threshold_high=85.0,
 confidence_low=0.5,
 max_hops_low=0,
 max_hops_mid=1,
 max_hops_high=5,
 fallback_on_resource_constraint=True,
 degraded_mode_max_hops=2
)
```

## [1.4.3] - 2025-10-27

### Internationalization & Translation

#### Complete English Translation
- ** System Prompts** - All AI system prompts translated to English
 - Agent reasoning and critique prompts
 - Query enhancement and context expansion
 - Multi-hop reasoning workflow prompts
 - OSINT intelligence gathering prompts
- ** User-Facing Messages** - All UI messages and feedback translated
 - Error messages and warnings
 - Help text and command descriptions
 - Settings menu and configuration options
 - Status messages and confirmations
- ** GitHub Templates** - Complete translation of repository templates
 - Bug report template (bug_report.yml)
 - Feature request template (feature_request.yml)
 - Documentation issue template (documentation.yml)
 - Pull request template (pull_request_template.md)
 - CODEOWNERS file
- ** Code Documentation** - Docstrings and comments translated
 - Function and class docstrings
 - Inline code comments
 - Script descriptions and usage instructions
- ** Preserved Functionality** - Maintained German text where necessary
 - German name detection regex patterns
 - Multilingual test data
 - Locale-specific formatting

#### Technical Details
- 26 files changed with comprehensive translation updates
- All core modules updated (agent.py, main.py, langgraph_agent.py)
- OSINT module fully translated (query_enhancer.py, all intelligence modules)
- Utility scripts and health monitoring translated
- GitHub workflow and issue templates standardized in English

## [1.4.2] - 2025-10-26

### Security Hardening & DoS Protection (Production-Ready)

#### Security Features (NEW!)
- ** Prompt Injection Protection**
 - Unicode normalization (NFKC) to prevent bypass attacks
 - Dangerous pattern detection (SQL injection, XSS, command injection)
 - Length limits (5000 characters) with validation
 - External content marking for context separation
 - 9 comprehensive tests covering attack vectors
- ** Enhanced SSRF Protection**
 - DNS rebinding detection with dual-check validation
 - AWS metadata endpoint blocking (169.254.169.254)
 - Localhost and private IP range blocking (RFC 1918)
 - IPv6 protection (link-local, unique-local)
 - Hostname resolution validation before requests
 - URL scheme validation (blocks file://, ftp://, gopher://)
 - 44 comprehensive tests across all attack vectors
- ** HTTP Redirect Validation**
 - Manual redirect following with SSRF validation per hop
 - Maximum 5 redirect chain length (prevents infinite loops)
 - Validates every redirect target against SSRF rules
 - Blocks redirects to localhost, private IPs, AWS metadata
 - HTTP 303 special handling (converts POST to GET)
 - 16 tests for safe redirects, malicious targets, chain limits
- ** XSS Protection**
 - HTML entity escaping (<, >, &, ", ')
 - Script tag removal with comprehensive patterns
 - Event handler filtering (onclick, onerror, etc.)
 - Dangerous URL protocol blocking (javascript:, data:, vbscript:)
 - 31 tests covering XSS attack vectors
- ** Path Traversal Protection**
 - Plugin name validation with Unicode normalization
 - Whitelist-based character validation (alphanumeric, -, _)
 - Forbidden names blacklist (., .., config, secret, etc.)
 - Path verification (ensures files stay in plugins/ directory)
 - Windows reserved name blocking (con, prn, aux, nul, etc.)
 - 51 tests for traversal attacks and edge cases
- ** Redis Rate Limiting (DoS Protection)**
 - **Token Bucket algorithm** with burst support
 - **Distributed rate limiting** across multiple API servers
 - **Per-endpoint limits**: /query (10/min), /osint/query (5/min), default (60/min)
 - **Per-user tracking** with API key hashing (HMAC-SHA256, keyed with an application secret)
 - **Connection pooling** for efficient Redis usage
 - **Graceful degradation**: Falls back to in-memory if Redis unavailable
 - **Rate limit headers**: X-RateLimit-Limit, X-RateLimit-Remaining, X-RateLimit-Reset
 - **Retry-After header** on 429 responses
 - **Redis key injection prevention** with input sanitization
 - 41 comprehensive tests (22 unit + 19 integration)
- ** Security Headers**
 - Content-Security-Policy (CSP) prevents XSS
 - X-Frame-Options: DENY (prevents clickjacking)
 - X-Content-Type-Options: nosniff (prevents MIME sniffing)
 - X-XSS-Protection: 1; mode=block
 - Referrer-Policy: strict-origin-when-cross-origin
 - Permissions-Policy (disables geolocation, camera, etc.)
 - HSTS (Strict-Transport-Security) for HTTPS
 - 7 tests for header validation
- ** API Key Hashing**
 - HMAC-SHA256 hashing for API keys in logs (keyed to prevent reversal and exposure)
 - 16-character truncated hash for uniqueness
 - IP address and special value preservation
 - 4 tests for hashing consistency and security
- ** Memory Store User Limits**
 - Per-user quotas (100 entries per category)
 - Global limits (1000 total entries)
 - User ID tracking for all stored data
 - Quota status reporting and enforcement
 - 22 tests for isolation and security

#### Testing & Quality
- **225+ Security Tests** (all passing )
 - Comprehensive coverage across all security features
 - Unit tests for individual components
 - Integration tests for FastAPI middleware
 - Edge case and attack vector validation
- **Test Organization**
 - Organized into `tests/security/` directory
 - Automated discovery in health dashboard
 - CI/CD ready test suite

#### Dependencies
- **redis>=5.0.0** - Distributed rate limiting backend
- **fakeredis>=2.20.0** - Redis mocking for tests
- **urllib3>=2.5.0** - Security fixes (CVE-2025-50181, CVE-2025-50182)

#### Configuration
- **Redis Rate Limiting**
 - `REDIS_URL` environment variable (default: redis://localhost:6379/0)
 - Per-endpoint rate limits in `utils/redis_rate_limiter.py`
 - Connection pool configuration (max 50 connections)
 - Auto-retry on timeout
- **Security Settings**
 - `ALLOWED_HOSTS` - Trusted host middleware
 - `ALLOWED_ORIGINS` - CORS configuration
 - `CRAWLLAMA_DEV_MODE` - Development mode bypass

#### Performance
- **Rate Limiting**: O(1) Redis operations with connection pooling
- **Token Bucket**: Efficient sliding window calculation
- **Distributed**: Scales across multiple API servers
- **Graceful Fallback**: In-memory rate limiting if Redis unavailable

#### Security Compliance
- **OWASP Top 10 2021** Compliance
 - A03:2021 – Injection (Prompt Injection, SQL, XSS)
 - A10:2021 – Server-Side Request Forgery (SSRF)
 - A04:2021 – Insecure Design (Rate Limiting, DoS Protection)
 - A05:2021 – Security Misconfiguration (Headers, CSP)
- **GDPR Compliance**: User data isolation and quotas
- **Ethical Standards**: Rate limiting for respectful API usage

#### Migration Notes
- **Existing Deployments**: Redis optional - falls back to in-memory
- **No Breaking Changes**: All existing functionality preserved
- **Recommended**: Deploy Redis for production environments
- **Environment Variables**: See `.env.example` for Redis configuration

#### Documentation
- **Security Tests**: `tests/security/` directory with comprehensive examples
- **Rate Limiting**: `utils/redis_rate_limiter.py` with detailed docstrings
- **Integration**: `app.py` middleware implementation examples

---

### Email Vulnerability Intelligence & Breach Storage

#### Email Vulnerability Scanner (NEW!)
- **EmailVulnerabilityIntel** - Breach/Leak detection without API keys
 - Local breach database scan (unlimited, free)
 - LeakCheck.io FREE API integration (3 queries/day)
 - DeHashed free search (limited web search)
 - GitHub leak detection (with GITHUB_TOKEN, 5000/hour free)
 - Email hash generation (MD5, SHA1, SHA256) for anonymous lookups
 - Severity level calculation (none, low, medium, high, critical)
 - Supports TXT/CSV combo lists (email:password, email|password)

#### Memory Breach Storage (NEW!)
- **Automatic Storage** of breach data during email scans
 - Persistent storage in `data/memory.json`
 - HIBP breach data (pwned status, breach count, paste count)
 - Vulnerability/leak data (leak count, sources, severity)
 - Timestamps (last_checked, last_updated)
 - Status indicators: SAFE , EXPOSED , COMPROMISED 
- **New Memory Store Functions**
 - `update_email_breach_info()` - Store/update breach data
 - `get_email_with_breach_info()` - Retrieve email with breach summary
 - `format_email_breach_report()` - Formatted report generator
 - Automatic metadata update for existing emails

#### Free APIs & Tools
- **LeakCheck.io** - 3 free queries/day, no registration
- **DeHashed** - Free web search, details with login
- **GitHub API** - 5000 queries/hour with Personal Access Token
- **Local Lists** - Efficient line-by-line scanning of large files

#### Documentation
- `VULNERABILITY_INTEL.md` - Setup guide for all options (free & paid)
- `MEMORY_BREACH_STORAGE.md` - API documentation, examples, best practices
- `test_vuln_intel.py` - Test script for vulnerability intelligence
- `test_memory_breach.py` - Test script for memory breach storage

---

### Memory Store Complete Implementation & OSINT Fixes (from earlier in v1.4.2)

#### Added (Memory Store & OSINT)
- **Persistent Memory Store** (`core/memory_store.py`) - NEW in v1.4.2!
 - Survives session `clear` command - data persists across sessions
 - Store emails, phones, IPs, usernames, domains, and notes
 - Automatic JSON serialization with timestamps and metadata
 - Full CRUD operations: remember, recall, forget, clear
 - Search across all categories with keyword matching
 - Export/Import functionality for data portability
 - Summary statistics and usage tracking
 - **No data loss** - configurable auto-clear behavior
- **Memory Commands** - Complete set
 - `remember email:test@example.com` - Store email address
 - `remember phone:+491234567890` - Store phone number
 - `remember ip:192.168.1.1` - Store IP address
 - `remember username:johndoe` - Store username
 - `remember domain:example.com` - Store domain
 - `remember note:"Important finding"` - Add note
 - `recall` - Show all stored data
 - `recall emails` - Show only emails
 - `recall search:keyword` - Search all categories
 - `forget email:test@example.com` - Remove specific entry (NEW!)
 - `forget category:emails` - Clear entire category (NEW!)
 - `forget all:true` - Clear all memory (NEW!)
- **Memory Store Forget Command** (`forget` operator)
 - Delete specific entries: `forget email:test@example.com`
 - Clear entire categories: `forget category:emails`, `forget category:phones`
 - Clear all memory: `forget all:true`
 - Support for all data types: email, phone, ip, username, domain
 - English language support: "forget email:test@test.com"
 - Real-time feedback with success/error messages
 - Integration with OSINT query parser
 - Help text in main UI with usage examples
- **Health Dashboard Integration**
 - New **Memory Store Panel** in live dashboard
 - Real-time metrics: total entries, file size, category breakdown
 - Color-coded status: green (<100 entries), yellow (100-500), red (>500)
 - Category-specific counts: emails, phones, IPs, usernames, domains, notes
 - Live updates with forced reload every cycle
- **Memory Settings**
 - `config.json`: `memory.enabled`, `memory.auto_clear_on_clear`
 - `memory.max_entries` - Warning threshold
 - `memory.max_file_size_mb` - Size limit
 - Settings command: `settings memory` - Configure memory behavior
 - Status command shows memory usage and statistics
- **OSINT Tool Memory Integration** (`tools/osint_tool.py`)
 - Memory operation handlers: `_handle_remember()`, `_handle_recall()`, `_handle_forget()`
 - Integration with query parser for memory operators
 - Natural language support: "Store all emails from source [1]"

#### Fixed
- **OSINT Query Parser Priority**
 - Memory operators (forget, remember, recall) now parsed FIRST
 - Prevents conflicts with email:/phone:/ip: operators
 - Fixed: `forget email:test@test.com` no longer misinterpreted as email lookup
 - Improved regex pattern: `\S+` to match emails, IPs with special characters
- **Phone Number Exclude Pattern**
 - Fixed: "040 822268-0" no longer parsed as "040 822268" with exclude=[0]
 - Exclude pattern now requires space before `-` to avoid matching phone extensions
 - Pattern changed from `r'-(\w+)'` to `r'\s-(\w+)(?=\s|$)'`
- **Health Dashboard Updates**
 - Memory Store panel now force-reloads data every update cycle
 - Added `memory._load()` call in SystemMonitor for live updates
 - Fixed stale data display issue

#### Changed
- **OSINT Operator Parsing Order**
 - Priority: Memory operators → Standard operators → Text extraction
 - Ensures forget/remember/recall commands take precedence
 - Prevents operator keyword conflicts (e.g., "email:" in forget context)
- **Test Organization**
 - Tests reorganized into category subdirectories (unit/, integration/, osint/, quality/, robustness/, multihop/, other/)
 - Updated test_collector.py to discover tests in subdirectories
 - Maintains backward compatibility with pytest discovery

#### Technical
- Modified `core/osint/query_parser.py`: Reorganized operator parsing sequence
- Modified `core/agent.py`: Added `_process_forget_command()`, `_auto_store_intel()`, `_get_memory_store_context()` methods
- Modified `main.py`: Added Memory Store help section with examples and settings UI
- Modified `core/health/system_monitor.py`: Force memory reload for live updates
- Modified `core/health/test_collector.py`: Support for test subdirectories
- Added `core/memory_store.py`: Complete Memory Store implementation
- Test suite: `test_forget.py` validates parsing and memory operations
- Test suite: `tests/unit/test_memory_store.py` with 44 comprehensive tests

## [1.4.1] - 2025-10-26

### Enhanced OSINT System & Batch Processing

#### Added
- **IP Intelligence Module** (`core/osint/ip_intel.py`)
 - Comprehensive IPv4/IPv6 address analysis
 - Multi-service geolocation (ipinfo.io, ip-api.com, ipwhois.app, freegeoip.app)
 - ISP and organization identification
 - Security reputation analysis and VPN/proxy detection
 - Reverse DNS lookup and WHOIS information
 - Network range analysis
 - **No API keys required** - completely free data extraction
- **Enhanced Social Intelligence**
 - Expanded to **12 social media platforms**: GitHub, LinkedIn, Twitter, Instagram, Facebook, YouTube, Reddit, Pinterest, TikTok, Snapchat, Discord, Steam
 - Multiple check URLs per platform for improved detection rates
 - Enhanced data extraction with BeautifulSoup parsing
 - Robots.txt compliance checking for ethical scraping
 - User-agent rotation and rate limiting
- **Batch Processing for Intelligence**
 - **Email Batch Analysis**: `email:test@example.com user@domain.com admin@site.com`
 - **Phone Batch Analysis**: `phone:+491234567890 +441234567890 +331234567890`
 - Summary statistics: valid/invalid counts, disposable emails, phone types, countries
 - Compliance checking for each target
 - Formatted output with status icons ()
- **Auto-Query Type Detection**
 - Automatic IP address detection in queries
 - Smart username pattern recognition
 - `ip:` operator support in query parser
 - Seamless integration with existing OSINT operators
- **Documentation Reorganization**
 - **6 organized categories**: getting-started/, guides/, health/, osint/, development/, security/
 - **22 documentation files** properly categorized and cross-linked
 - Improved navigation system across all documentation
 - Centralized documentation index in `docs/README.md`

#### Enhanced
- **Query Parser** (`core/osint/query_parser.py`)
 - Enhanced operator support and parsing logic
 - Improved pattern matching for OSINT queries
- **System Monitor** (`core/health/system_monitor.py`)
 - Enhanced metrics collection
 - Real-time performance tracking
- **CLI Helper** (`utils/cli_helper.py`)
 - Updated examples with batch processing commands

#### Changed
- **OSINT Output**: Enhanced formatting for batch results with summaries
- **Settings Menu**: Reorganized configuration sections
- **Status Command**: Shows comprehensive system statistics
- **Health Dashboard**: Improved layout and metrics display

#### Fixed
- Memory data persistence across sessions
- Batch processing for multiple OSINT targets
- Summary statistics calculation for batch operations

#### Security & Privacy
- **Memory Store File** (`data/memory.json`) added to `.gitignore`
- **Audit Logging**: All memory operations logged
- **Data Export**: JSON export for backup and analysis
- **Configurable Behavior**: Auto-clear option for sensitive data

#### Testing
- **Comprehensive Test Suite** (`tests/test_memory_store.py`)
 - 50+ unit tests covering all operations
 - CRUD operations: remember, recall, forget, clear
 - Search functionality across categories
 - Export/Import operations
 - Persistence verification
 - Edge cases and error handling
 - Singleton pattern validation

## [1.4.0] - 2025-10-25

#### Enhanced
- **OSINT Tool Integration** (`tools/osint_tool.py`)
 - `analyze_ip()` method for direct IP analysis
 - Auto-detection of IP queries without explicit operators
 - Enhanced social media analysis with `analyze_social_username()`
 - Improved error handling for all intelligence types
 - Comprehensive result formatting for agent consumption
- **Social Media Capabilities**
 - Platform-specific data extraction patterns
 - Cross-platform username correlation
 - Enhanced profile validation methods
 - Improved confidence scoring system
- **Agent Integration**
 - All 5 intelligence types available to agent: Email, Phone, Domain, Social, IP
 - Simple interface: `osint_search('ip:8.8.8.8')` or `osint_search('192.168.1.1')`
 - Auto-detection removes need for explicit operators
 - Formatted output optimized for LLM consumption

#### Changed
- **Documentation Structure**: Reorganized from flat structure to categorized folders
- **OSINT Capabilities**: Extended from 3 to 5 intelligence types
- **Social Platform Coverage**: Expanded from 8 to 12 platforms
- **Data Extraction**: Enhanced from basic checks to comprehensive profile analysis

#### Fixed
- **Link Navigation**: Updated all cross-references after documentation reorganization
- **Social Intelligence**: Improved detection accuracy with multiple URL patterns
- **Query Parsing**: Better handling of mixed query types and auto-detection

#### Security & Privacy
- **Ethical Data Collection**: Robots.txt compliance for all web scraping
- **Rate Limiting**: Respectful scraping with configurable delays
- **No API Dependencies**: Privacy-friendly approach without external API requirements
- **Audit Logging**: All OSINT operations logged for compliance

## [1.4.0] - 2025-10-25

### Documentation & Project Structure

#### Added
- **Comprehensive Compliance Documentation**
 - LICENSE (MIT)
 - CONTRIBUTING.md (PR workflow, coding standards, testing)
 - CODE_OF_CONDUCT.md (Contributor Covenant 2.1)
 - SECURITY.md (Vulnerability reporting via GitHub)
 - CHANGELOG.md (Complete release history)
- **GitHub Templates**
 - Issue templates (Bug Report, Feature Request, Documentation)
 - Pull Request template
 - CODEOWNERS file
- **Release Process Documentation**
 - docs/RELEASE_PROCESS.md (Versioning, workflow, checklists)
 - docs/SECRET_LEAK_RESPONSE.md (Emergency plan for secret leaks)
 - docs/PRE_RELEASE_CHECK.md (Comprehensive release checklist)
- **Project Structure Overhaul**
 - docs/README.md (Central documentation overview)
 - docs/PROJECT_STRUCTURE.md (Detailed directory structure)
 - docs/STRUCTURE_CLEANUP_SUMMARY.md (Cleanup documentation)
- **Navigation System**: All Markdown files equipped with navigation links

#### Changed
- **Root Directory Cleaned Up**: Only 8 essential files (README, LICENSE, CONTRIBUTING, etc.)
- **docs/ Organized**: 19 documentation files logically grouped
- **README Optimized**: Release highlights instead of full version history (→ CHANGELOG.md)
- **.env.example Verified**: Only placeholders, no real secrets
- **.gitignore Extended**: All sensitive files excluded

#### Security
- **Security Audit Completed**
 - Dependency security check (pip-audit)
 - Secret scanning (local + GitHub)
 - Static code analysis documented
 - Branch protection recommended
- **95 of 97 Tests Passed** (2 skipped - integration tests)

### Removed
- INSTALLATION.md, PRE_RELEASE_CHECK.md from root (→ docs/)

## [1.3.0] - 2025-01-24

### Code Quality & Performance (Major Release)

#### Added
- **tiktoken Integration**: Accurate token counting instead of chars/4 approximation
- **Retry Logic**: LLM client with tenacity (3x retries, exponential backoff 1-10s)
- **Smart Cache Management**: Configurable max_size_mb (500MB default) with LRU eviction
- **Configurable Startup**: `cache.clear_on_startup` option (default: false, only expired)
- **9 New Tests**: Comprehensive tiktoken integration tests (100% passing)

#### Changed
- **Major Refactoring**: `_query_with_tools()` from 246 → 37 lines (split into 11 focused methods)
 - `_should_use_web_search()`
 - `_execute_web_search()`
 - `_should_use_rag()`
 - `_execute_rag_search()`
 - `_build_context()`
 - `_estimate_tokens()`
 - `_generate_response()`
 - `_handle_search_error()`
 - `_log_query_stats()`
- **Better Maintainability**: Smaller, focused methods for easier maintenance
- **Token Counting**: `estimate_tokens()` now uses tiktoken instead of chars/4

#### Fixed
- Cache overflow with large embeddings due to LRU eviction
- LLM client timeout without retry logic
- Inaccurate token estimation causing context overflow

#### Performance
- **Token Estimation**: 10x more precise than chars/4 method
- **Cache Management**: Automatic cleanup on max_size_mb exceedance
- **Retry Logic**: More robust LLM communication

## [1.2.0] - 2025-01-24

### OSINT Features & Health Monitoring

#### Added
- **OSINT Module** (`core/osint/`)
 - Advanced search operators (site:, inurl:, intext:, filetype:, email:, phone:)
 - Email intelligence (validation, MX records, disposable detection, variations)
 - Phone intelligence (validation, carrier lookup, country detection, formatting)
 - AI query enhancement (query variations, operator suggestions, entity detection)
 - Compliance module (rate limiting, terms of use, audit logging)
- **Health Monitoring Dashboard** (`core/health/`)
 - Live system monitor (CPU, RAM, disk, network)
 - Component health checks (LLM, cache, RAG, tools)
 - Performance tracking (response times, throughput, percentiles)
 - Alert system (threshold-based warnings)
 - Rich terminal UI with live updates
- **Interactive Settings Menu**: Category-based configuration (llm, search, rag, cache, osint)
- **Restart Command**: Restart agent without exiting
- **Context Usage Tracker**: Real-time token usage monitoring

#### Changed
- **Max Tokens Increased**: 10,000 → 16,000 for RTX 3080+ GPUs
- **OSINT Configuration**: Configurable max_results, rate_limits for Email/Phone/General
- **Safesearch Quality Filter**: off/moderate/strict for OSINT results

#### Fixed
- OSINT cache reference issue (quelle/source commands)
- Session persistence with OSINT queries
- Email/Phone intelligence errors with empty results

#### Changed
- **Max Tokens**: 10,000 (optimized for RTX 3080+)
- **CLI UX**: Improved user guidance with visual elements

## [1.1.0] - 2025-01-23

### Phase 3 & 4: Intelligence + Production

#### Added

##### Multi-Hop Reasoning (LangGraph)
- **LangGraph Agent** (`core/langgraph_agent.py`)
 - 6-node workflow: Router → Initial Search → Analyze → Follow-Up → Synthesize → Critique
 - Configurable confidence threshold & max hops
 - Self-critique loop for quality assurance
- **Parallel Search** (`utils/parallel_search.py`)
 - Multi-aspect searches with ThreadPoolExecutor
 - Entity comparison for complex queries
- **Lazy Loading** (`core/lazy_loader.py`)
 - On-demand loading for tools and plugins
 - Performance optimization

##### Production Features
- **FastAPI REST API** (`app.py`)
 - 8+ endpoints: `/query`, `/plugins`, `/stats`, `/health`, etc.
 - Auto-documentation: Swagger UI + ReDoc
 - Multi-user support with SQLite session management
- **Plugin System** (`core/plugin_manager.py`)
 - Dynamic loading/unloading
 - Metadata support
 - Plugin discovery
- **Enhanced CLI** (`utils/cli_helper.py`)
 - Rich formatting (tables, trees, Markdown)
 - Interactive commands
 - Progress tracking

##### Performance Optimizations
- **Async Operations** (`utils/async_utils.py`)
 - Parallel HTTP requests with aiohttp
 - Batch processing for RAG
- **Resource Monitoring** (`utils/resource_monitor.py`)
 - RAM usage tracking
 - Auto garbage collection
 - Performance metrics
- **RAG Optimizations** (`tools/rag.py`)
 - Batch processing
 - Multi-query search
 - Hybrid search
 - Relevance filtering

#### Changed
- **Setup Scripts**: `setup.bat` / `setup.sh` for automated installation
- **Run Scripts**: `run.bat` / `run.sh` for easy startup
- **Systemd Service**: `crawllama.service` for Linux deployment

#### Documentation
- **Comprehensive Guides**:
 - `docs/LANGGRAPH_GUIDE.md` - Multi-Hop Reasoning
 - `docs/PLUGIN_TUTORIAL.md` - Plugin Development
 - `docs/OSINT_USAGE.md` - OSINT Features
 - `docs/HEALTH_MONITORING.md` - Health Dashboard

## [1.0.0] - 2025-01-22

### Initial Production Release

#### Added

##### Core Features
- **Ollama Integration** (`core/llm_client.py`)
 - Local LLM support (qwen3:4b, deepseek-r1:8b, llama3, mistral)
 - Streaming support
 - Retry logic with tenacity
- **Multi-Source Web Search** (`tools/web_search.py`)
 - DuckDuckGo (primary)
 - Brave Search API (fallback)
 - Serper API (fallback)
- **Wikipedia Integration** (`tools/wiki_lookup.py`)
 - German/English support
 - Summary + full-text
- **RAG System** (`tools/rag.py`)
 - ChromaDB + Sentence Transformers
 - Semantic search
 - Document chunking
- **Tool Orchestration** (`core/agent.py`)
 - Automatic tool selection via LLM
 - Context management
 - Session persistence

##### Robustness Features
- **Fallback System** (`core/fallback_manager.py`)
 - Multi-tier fallbacks
 - Automatic provider switching
 - Cache fallback
- **Rate Limiting** (`utils/rate_limiter.py`)
 - Configurable limits
 - robots.txt checks
- **Domain Blacklist** (`utils/domain_blacklist.py`)
 - Malware/spam/tracking filtering
 - Pattern matching
- **Safe Fetch** (`utils/safe_fetch.py`)
 - Timeout handling
 - Proxy support
 - SSL verification
- **Smart Caching** (`core/cache.py`)
 - TTL-based
 - Hash keys
 - Expiry management

##### CLI Features
- **Interactive Mode**
 - Rich formatting
 - History management
 - Session persistence
- **Commands**
 - `clear` - Reset session
 - `stats` - Display statistics
 - `save`/`load` - Save/load session
 - `exit`/`quit` - Exit

#### Testing
- **Comprehensive Test Suite** (`tests/`)
 - Unit tests
 - Integration tests
 - Mocking with pytest-mock
 - 80%+ coverage
- **Test Files**:
 - `test_web_search.py`
 - `test_fallback_manager.py`
 - `test_cache.py`
 - `test_domain_blacklist.py`
 - `test_llm_client.py`
 - `test_integration.py`

#### Configuration
- **config.json**: Central configuration
- **.env Support**: API keys & secrets
- **Flexible Settings**: LLM, Search, RAG, Cache, Security

#### Documentation
- **README.md**: Main documentation
- **INSTALLATION.md**: Installation guide
- **docs/setup.md**: Setup guide
- **docs/QUICKSTART.md**: Quickstart

## [0.1.0] - 2025-01-20

### Initial Beta Release

#### Added
- Basic Ollama LLM integration
- Simple web search (DuckDuckGo)
- Basic CLI
- Simple caching
- Project structure setup

---

## Release Type Definitions

- **Major (X.0.0)**: Breaking changes, major new features
- **Minor (x.X.0)**: New features (backward-compatible)
- **Patch (x.x.X)**: Bug fixes, minor improvements

## Changelog Categories

- **Added**: New features
- **Changed**: Changes to existing features
- **Deprecated**: Features to be removed soon
- **Removed**: Removed features
- **Fixed**: Bug fixes
- **Security**: Security fixes

[Unreleased]: https://github.com/arn-c0de/Crawllama/compare/v1.4.2...HEAD
[1.4.2]: https://github.com/arn-c0de/Crawllama/compare/v1.4.1...v1.4.2
[1.4.1]: https://github.com/arn-c0de/Crawllama/compare/v1.4.0...v1.4.1
[1.4.0]: https://github.com/arn-c0de/Crawllama/compare/v1.3.0...v1.4.0
[1.3.0]: https://github.com/arn-c0de/Crawllama/compare/v1.2.0...v1.3.0
[1.2.0]: https://github.com/arn-c0de/Crawllama/compare/v1.1.1...v1.2.0
[1.1.1]: https://github.com/arn-c0de/Crawllama/compare/v1.1.0...v1.1.1
[1.1.0]: https://github.com/arn-c0de/Crawllama/compare/v1.0.0...v1.1.0
[1.0.0]: https://github.com/arn-c0de/Crawllama/compare/v0.1.0...v1.0.0
[0.1.0]: https://github.com/arn-c0de/Crawllama/releases/tag/v0.1.0
