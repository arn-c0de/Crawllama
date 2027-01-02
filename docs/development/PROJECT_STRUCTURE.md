# Project Structure

> **Status:** Current | **Version:** v1.5.0 | **Last Updated:** 2027-01-01 | **Last Reviewed:** 2027-01-01

**Navigation:** [Home](../../README.md) | [Docs](../README.md) | [Contributing](../../.github/CONTRIBUTING.md)

---

This page lists the directories and the most important modules. Each module starts with a docstring that describes it in more detail.

## Root Directory

```
Crawllama/
├── main.py                    # CLI entry point
├── app.py                     # FastAPI application entry point
├── mcp_server.py              # MCP server (tools for Claude Code and other clients)
├── setup.sh / setup.bat       # Interactive setup (needs uv)
├── run.*, run_api.*          # Launchers for CLI and API (.sh / .bat)
│
├── _version.py                # Source of __version__ (keep pyproject.toml in sync)
├── pyproject.toml / uv.lock   # Metadata, extras, constraints / locked versions
├── pytest.ini                 # Pytest configuration
├── .env.example               # Template for .env
├── config.json                # Local configuration (git-ignored)
│
├── api/                       # FastAPI server
├── arena/                     # Model Arena & regression harness (python -m arena)
├── cli/                       # Interactive CLI
├── core/                      # Agent, LLM clients, memory, plugins, health, OSINT
├── tools/                     # Search, ranking, RAG, page reader, Wikipedia, OSINT tool
├── utils/                     # Security, HTTP, Tor, rate limiting, text helpers
├── plugins/                   # Plugin files (example_plugin.py)
├── static/                    # Web UI served at / (index.html, no build step)
│   ├── css/                   # Stylesheets by area; index.html sets their order
│   ├── locales/               # Translations: one file per language, index.js lists them
│   └── js/                    # app.js (start), shared modules (dom, widgets, overlays, storage, api, i18n, ...)
│       ├── chat/              # Parts of the chat page; state.js holds the shared state
│       └── dialogs/           # One module per dialog
├── config/                    # config.json.example, CodeQL and Bandit config, dependency review list
├── deployment/                # systemd unit (crawllama.service)
├── scripts/                   # Setup, maintenance and check scripts, health dashboard
├── tests/                     # Test suite
├── docs/                      # Documentation
├── wiki/                      # GitHub Wiki pages
├── data/                      # Blacklist plus runtime data, caches, sessions, exports (mostly git-ignored)
├── logs/                      # Application and audit logs (git-ignored)
├── .git-hooks/                # Optional CodeQL pre-commit and pre-push hooks
└── .github/                   # Workflows, templates, contributing guide, code of conduct, security policy
```

## `docs/` — Documentation

The [documentation index](../README.md) lists every document with its status.

| Directory | Content |
|-----------|---------|
| `getting-started/` | Installation, first steps, configuration |
| `guides/` | Feature guides, API and configuration reference |
| `osint/` | OSINT guides and plans |
| `health/` | Health monitoring and test dashboard |
| `security/` | API hardening, leak runbook, older security report |
| `development/` | Structure, plans, audit notes, known bugs |

## Code Structure

### `api/` — FastAPI Server

```
api/
├── agent_reload.py      # Settings changes & agent restart inside the running API
├── app_config.py        # Loaded config.json and its write lock
├── chat_runs.py         # Background answers for web chats with live progress
├── chats.py             # Saved chats of the web UI (transcript & agent session per chat)
├── constants.py         # Request limits & validation constants
├── dependencies.py      # Authentication, role, CSRF & rate-limit dependencies
├── errors.py            # Maps failures to HTTP errors
├── middleware.py        # Body limit, hosts, CSRF origin check, audit, headers, CORS
├── models.py            # Pydantic request/response models
├── reference.py         # OpenAPI reference page without third-party requests
├── runtime.py           # Shared runtime components, per-principal binding & agent_session
├── security_config.py   # Secrets, client IP & development-mode guard
├── sessions.py          # Conversation session per principal
├── startup.py           # Security preflight checks & component wiring
├── validation.py        # Input validators & config redaction
├── webui_settings.py    # Settings the web UI may edit (fields of the CLI's /settings)
├── worker_queue.py      # Serializes operations that share a resource
└── routers/
    ├── admin.py         # /admin/roles/*, /admin/audit/*, /admin/api-keys/*
    ├── chats.py         # /chats (saved web UI chats per principal)
    ├── config.py        # GET/PATCH /config
    ├── documents.py     # /documents (local documents)
    ├── memory.py        # /memory, /memory/remember, /recall, /stats, /forget
    ├── osint.py         # /osint/query, /osint/company, /osint/company/history
    ├── plugins.py       # /plugins, /plugins/{name}/load|unload|reload, /tools
    ├── query.py         # /query, /query-adaptive
    ├── session.py       # /session/*, /cache/*
    ├── system.py        # /, /api, /health, /stats, /context/status, /csrf-token, /security-info, /dev/api-key
    └── webui.py         # /webui (state, model, settings, restart, plugin commands)
```

### `cli/` — Interactive CLI

```
cli/
├── bootstrap.py         # Provider setup, logging & cache maintenance
├── commands.py          # Slash commands (/help, /export-report, ...)
├── config.py            # Provider presets, session overrides & config edits
├── context_display.py   # Context and memory status
├── errors.py            # Shared CLI exception
├── ollama.py            # Model discovery, tag comparison & unloading
├── plugin_commands.py   # /plugins & plugin commands
├── providers.py         # LLM provider registry
├── settings_editor.py   # /settings menu, built from the SETTINGS table
├── startup_checks.py    # Provider, directory, proxy & Tor checks
└── ui.py                # Shared Rich console
```

### `core/` — Application Core

```
core/
├── adaptive_hops.py / adaptive_integration.py  # Complexity detection, strategy & escalation
├── langgraph_agent.py         # Multi-hop reasoning agent
├── agent_runtime.py           # Ownership and release of agent resources
├── bootstrap.py               # Component construction shared by CLI and API
├── llm_client.py              # Ollama client
├── llm_protocol.py            # LLMClient: interface shared by Ollama and cloud clients
├── ollama_http.py / ollama_response.py  # Ollama transport & reply decoding
├── cloud_llm_client.py / cloud_http.py  # OpenAI, Anthropic & Groq clients & their transport policy
├── live_draft.py              # Passes an answer to the web chat while the model writes it
├── model_registry.py          # Default model & context windows
├── context_manager.py / prompt_budget.py  # Token counting, prompt assembly & truncation
├── decision_markers.py        # Parses decision markers in model replies
├── cache.py                   # Disk cache for pages and search results
├── fallback_manager.py / robustness.py  # Fallbacks, retries & timeouts
├── unified_loader.py          # Lazy loading of tools & resources
├── report_exporter.py         # Encrypted MD/TXT report export
├── telemetry.py               # Event sink, inactive by default
├── api_key_manager.py         # Managed API keys & rotation
├── audit_logger.py            # Audit log (JSON, owner-only)
├── csrf_manager.py            # CSRF tokens (Redis or memory)
├── rbac_manager.py            # Roles (Redis or memory)
├── security_storage.py        # Storage backends of the API-key, role & CSRF managers
├── _exports.py                # Lazy package exports
├── hallu_detect.py / memory_store.py / plugin_manager.py  # Compatibility imports
│
├── agent/                     # SearchAgent
│   ├── agent.py               # Coordinator
│   ├── routing.py             # route_query: routing shared by CLI, web chat & /query-adaptive
│   ├── tools_flow.py          # Tool routing & final answer
│   ├── result_flow.py         # Questions about numbered search results (+ result_*.py)
│   ├── source_context.py      # Context from saved sources
│   ├── osint_flow.py          # OSINT queries (+ osint_email|entity|phone|search_flow.py)
│   ├── context_builder.py     # Conversation context
│   ├── session.py             # Session state (+ session_checkpoint.py, session_restore.py)
│   ├── intents.py / followups.py / search_query.py  # Query understanding
│   ├── intel_flow.py / memory_commands.py / memory_forget.py  # Memory storage, commands & deletion
│   ├── injection_guard.py / privacy_guard.py  # Refuse prompt injection & private-data requests
│   ├── answers.py / confidence.py / multihop_search.py  # Answer checks & multi-hop handoff
│   ├── response_cache.py      # Rules for cached answers
│   └── constants.py           # Patterns, operators & messages
│
├── hallu/                     # Hallucination detection: detector, fact checker, context analyzer
├── memory/                    # Memory store: operations, persistence, quotas, sanitization, export
├── plugins/                   # Plugin system: manager, loader, SHA-256 verification, lifecycle, tool routing
├── health/                    # Monitoring, alerts, component checks, Tk and Rich dashboards, test runner
└── osint/                     # OSINT modules
    ├── module.py              # IntelModule protocol (analyze/format) & module registry
    ├── query_parser.py / query_enhancer.py  # Operators & query variations
    ├── email_intel.py / email_vuln.py  # Email analysis & breach lookups
    ├── phone_intel.py         # Phone parsing & variations
    ├── ip_intel.py            # Geolocation, network & reverse DNS
    ├── domain_intel.py        # DNS records, hosting location, port 443 check
    ├── social_intel.py / social_platforms.py  # Username and profile discovery
    ├── linkedin_api_intel.py  # Optional LinkedIn API
    ├── archive_provider.py    # Wayback Machine
    ├── company_history.py     # Changes of a company website
    ├── company_intel.py       # Company reports
    ├── compliance.py          # Terms, blacklist & rate limits
    ├── formatting.py / _common.py  # Report formatting & shared helpers
    └── sources/               # Breach sources: base.py, manager.py & one file per source
```

#### Lazy initialization

Use `get_unified_loader()` to share tool instances and resources within the process.

Concurrent requests for the same tool or resource share one initialization attempt.
The first caller supplies its arguments. Choose distinct resource names for different
configurations. A failed initialization can be retried. Clearing the cache during a
load lets existing callers finish while preventing the old result from being cached.
For a private resource cache, construct `UnifiedLoader(max_cached_resources=4)`.
The default capacity is ten entries. Zero disables retention between calls.

### `arena/` — Model Arena & Regression Harness

See the [Arena guide](../guides/ARENA.md) for usage.

```
arena/
├── cli.py / __main__.py       # Command line (run, compare, judge, eval, tournament, ...)
├── runner.py / coordinator.py / worker.py  # Execution, worktree per commit, worker process
├── eval.py / judging.py       # Answer evaluation against a baseline & judged A/B comparison
├── compare.py / statistics.py / report.py  # Comparison, regression gate & reports
├── tournament.py              # Ranking of profiles
├── history.py / drift.py      # History & drift attribution
├── coverage.py                # Capability-to-scenario coverage
├── schema.py / config.py / manifest.py / loader.py / store.py  # Models, run identity & storage
├── events.py / budget.py      # Event collection & cost limits
├── datasets.py / redact.py / retention.py  # Export, redaction & cleanup
├── collectors/                # Latency and token usage
├── drivers/                   # One driver per capability, plus live agent drivers
├── evidence/                  # Replay evidence & network guard
├── scoring/                   # Rules, LLM judge, backends & calibration
└── scenarios/                 # cases/, suites/ & profiles/
```

### `tools/` — Tools

```
tools/
├── web_search.py              # DuckDuckGo, Brave & Serper with fallback
├── search_options.py / search_ranking.py  # Search settings, re-ranking & profiles
├── page_reader.py             # Page download, text & contact extraction
├── wiki_lookup.py             # Wikipedia lookup
├── rag.py / rag_search.py     # SQLite document store & local ranking
├── documents.py               # Split added documents into passages
├── osint_tool.py              # OSINT tool (+ osint_formatting.py, osint_memory_ops.py)
├── import_breaches.py         # Imports breach lists into SQLite FTS5
└── tool_registry.py           # Registers tools for the agent
```

### `utils/` — Utilities

| Area | Modules |
|------|---------|
| Outgoing requests | `safe_fetch.py` (SSRF-safe client), `http_response.py` (size-limited provider requests), `validators.py` (URL/IP checks), `domain_blacklist.py`, `proxy_validator.py`, `tor_mode.py` |
| Rate limits & Redis | `rate_limiter.py` (also robots.txt), `redis_rate_limiter.py`, `redis_utils.py` |
| Untrusted text | `content_sanitizer.py`, `injection_detection.py`, `sanitize.py`, `text_cleaner.py`, `patterns.py` |
| Secrets & privacy | `secure_config.py`, `secure_hash.py`, `private_files.py` (owner-only files), `privacy.py` |
| Concurrency | `async_utils.py`, `workers.py`, `parallel_search.py`, `pending_loads.py`, `singleton.py` |
| General | `logger.py`, `cli_input.py`, `config_file.py`, `datetime_utils.py`, `tokens.py`, `units.py` |

Async batches preserve input order and limit the number of tasks created. Cancellation
stops pending work. A synchronous function that has already started retains its
worker slot until it exits. `parallel_map` applies a single timeout to the whole
batch, while `ParallelSearchManager` applies its timeout to each dispatched aspect.
Failed or timed-out aspects keep their position with a `None` value. If all workers
time out, remaining aspects are reported as timed out without starting them.

### `scripts/` — Scripts

| Script | Purpose |
|--------|---------|
| `health-dashboard.*` | Health monitor and test dashboard with launchers (.py / .sh / .bat) |
| `full-screening.sh` | Combined pytest and arena gate |
| `init_env.py` | Creates `.env` with generated secrets |
| `uv-env.sh` | Virtual environment location on shared folders |
| `check_docs.py`, `check_installed.py`, `check_packages.py` | Checks that also run in CI |
| `secret_scanner.py` | Searches the working directory for secrets |
| `install-hooks.*`, `run-codeql.*`, `check_issues.py`, `check_sarif.py` | CodeQL hooks, local scan & result check |
| `cleanup_memory.py`, `cleanup_nul.bat` | Cleanup helpers |
| `debug_ddgs.py`, `extract_all_functions.py` | Developer helpers |

### `tests/` — Test Suite

| Directory | Content |
|-----------|---------|
| `unit/` | Unit and regression tests |
| `integration/` | API, search and adaptive integration |
| `security/` | SSRF, CSRF, XSS, RBAC, route authorization, rate limits, prompt injection, sessions, file permissions |
| `osint/`, `multihop/`, `quality/`, `robustness/` | OSINT, multi-hop reasoning, hallucination detection, fallbacks |
| `arena/` | Model Arena |
| `frontend/` | Web UI (`app.test.cjs`) and web console (`console.test.cjs`) |
| `other/` | Health monitoring |
| `fixtures/` | Sample breach files |
