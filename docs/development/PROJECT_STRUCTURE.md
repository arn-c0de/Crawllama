# Project Structure

> **Status:** Current | **Version:** v1.4.12 | **Last Updated:** 2026-12-30 | **Last Reviewed:** 2026-12-30

---

**Navigation:** [Home](../../README.md) | [Docs](../README.md) | [Contributing](../../CONTRIBUTING.md)

---

## Root Directory

```
Crawllama/
├── README.md                  # Main documentation — start here
├── LICENSE / LICENSE_INFO.md  # License information
├── CONTRIBUTING.md            # Contribution guidelines
├── CODE_OF_CONDUCT.md         # Community code of conduct
├── SECURITY.md                # Security policy
├── CHANGELOG.md               # Release history
├── MODEL_ARENA_PLAN.md        # Full Model Arena design document
├── REFACTORING_IDEAS.md       # Codebase refactoring notes
│
├── _version.py                # Single source of truth for __version__ (1.4.12)
├── pyproject.toml             # Python metadata, extras & uv dependency constraints
├── uv.lock                    # Locked dependency versions
├── .env.example               # Environment variables template
├── config.json                # Local runtime configuration (git-ignored)
├── pytest.ini                 # Pytest configuration
├── .gitignore                 # Git ignore rules
│
├── main.py                    # CLI entry point
├── app.py                     # FastAPI application entry point
├── health-dashboard.py        # Health & test dashboard entry point
├── setup.sh / setup.bat       # uv-based setup scripts
├── run.sh / run.bat           # CLI launcher scripts
├── run_api.sh / run_api.bat   # REST API launcher scripts
├── health-dashboard.sh / .bat # Dashboard launcher scripts
├── full-screening.sh          # Combined pytest + arena CI/screening gate
│
├── api/                       # FastAPI server modules & routers
├── arena/                     # Model Arena & regression harness (python -m arena)
├── cli/                       # Interactive CLI helpers, commands & settings editor
├── config/                    # Configuration templates (config.json.example, etc.)
├── core/                      # Core agent, LLM, memory, hallucination, health & OSINT
├── tools/                     # Search, ranking, RAG, page reader, wiki & OSINT tools
├── utils/                     # Security, HTTP, Tor, rate-limiting & text utilities
├── plugins/                   # Plugin directory (example_plugin.py)
├── static/                    # Minimal web UI served by GET /
├── deployment/                # Systemd service unit (crawllama.service)
├── scripts/                   # Maintenance, audit & secret-scanner scripts
├── tests/                     # Automated test suite
├── docs/                      # Project documentation
├── wiki/                      # GitHub Wiki pages
├── data/                      # Runtime data, caches, embeddings & exports (git-ignored)
├── logs/                      # Runtime & audit logs (git-ignored)
└── .github/                   # GitHub Actions workflows & templates
```

---

## `docs/` — Documentation Directory

```
docs/
├── README.md                                  # Documentation index & navigation
├── SECURITY_AUDIT_2026-07-23.md               # Multi-domain security audit report
│
├── getting-started/                           # Installation & Quick Start
│   ├── INSTALLATION.md                        # Detailed installation (uv + Ollama)
│   ├── QUICKSTART.md                          # 5-minute quick start
│   ├── CONFIG_SETUP.md                        # config.json vs .env setup
│   └── ADAPTIVE_HOPS_QUICKSTART.md            # Adaptive Hops quick start
│
├── guides/                                    # Feature Guides
│   ├── ADAPTIVE_HOPS.md                       # Adaptive Agent Hopping architecture
│   ├── API_USAGE.md                           # REST API reference & examples
│   ├── ARENA.md                               # Model Arena & answer A/B harness
│   ├── CLI_PROVIDER_SELECTION.md              # Switching LLM providers in /settings
│   ├── CLOUD_LLM_INTEGRATION.md               # OpenAI, Anthropic, Groq & Ollama guide
│   ├── CONFIG_REFERENCE.md                    # Complete config.json & .env reference
│   ├── EXPORT_REPORT.md                       # Encrypted report export (/export-report)
│   ├── HALLUCINATION_DETECTION.md             # Hallucination detection & quality control
│   ├── LANGGRAPH_GUIDE.md                     # Multi-hop reasoning with LangGraph
│   ├── PLUGIN_TUTORIAL.md                     # Plugin development & security rules
│   ├── RAG_ANALYSIS.md                        # ChromaDB RAG architecture & analysis
│   ├── SEARCH_IMPROVEMENTS.md                 # Fallback chain, region & ranking profiles
│   ├── SEARCH_LIMITATIONS.md                  # DuckDuckGo limits & alternatives
│   └── TOR_MODE.md                            # Global Tor SOCKS5 mode & troubleshooting
│
├── osint/                                     # OSINT Guides & Plans
│   ├── OSINT_USAGE.md                         # OSINT quick guide & operator reference
│   ├── OSINT_CONTEXT_USAGE.md                 # Using OSINT results as session context
│   ├── SOCIAL_INTELLIGENCE.md                 # 12-platform social media intelligence
│   ├── PHONE_INTELLIGENCE.md                  # Phone parsing, auto-region & E.164 storage
│   ├── COMPANY_INTELLIGENCE.md                # Natural-language company intelligence
│   └── COMPANY_HISTORY_PLAN.md                # Planned Wayback company history feature
│
├── health/                                    # Health Monitoring & Test Dashboard
│   ├── HEALTH_MONITORING.md                   # Health monitoring system guide
│   ├── HEALTH_DASHBOARD.md                    # Tkinter GUI test dashboard guide
│   ├── HEALTH_FEATURES.md                     # Health monitoring feature overview
│   └── DASHBOARD_STARTER.md                   # Starter scripts quick start
│
├── development/                               # Architecture, Plans & Audit Notes
│   ├── PROJECT_STRUCTURE.md                   # This document
│   ├── 1.4.7-Breachdata-update-plan.md        # Historical modular breach plan (implemented)
│   ├── 1.4.11-doc-audit-code-findings.md      # Code findings from v1.4.11 doc audit
│   └── bugs/
│       └── delete_null_file.md                # Windows reserved `NUL` file cleanup guide
│
└── security/                                  # Security Guides & Reports
    ├── api-security-guide.md                  # API hardening (CSRF, RBAC, audit, keys)
    ├── SECRET_LEAK_RESPONSE.md                # Secret leak emergency runbook
    └── 1.4.7-security_analysis_report.md      # Historical v1.4.7 security analysis
```

---

## Code Structure

### `api/` — FastAPI Server Layer

```
api/
├── app_config.py        # FastAPI app configuration & CORS/host settings
├── constants.py         # API constants & limits
├── dependencies.py      # Auth, RBAC, CSRF & rate-limit FastAPI dependencies
├── middleware.py        # Security headers, CSRF origin check & audit middleware
├── models.py            # Pydantic v2 request/response models
├── runtime.py           # Shared runtime state & agent execution lock
├── security_config.py   # Startup security checks, client IP & dev-mode guard
├── sessions.py          # Per-principal isolated conversation session manager
├── startup.py           # Lifespan initialization (agents, adaptive, memory, plugins)
├── validation.py        # Input validation & sanitization helpers
└── routers/
    ├── admin.py         # /admin/roles/*, /admin/audit/*, /admin/api-keys/*
    ├── config.py        # GET/PATCH /config
    ├── memory.py        # /memory, /memory/remember, /memory/recall, /memory/forget
    ├── osint.py         # /osint/query, /osint/company
    ├── plugins.py       # /plugins, /plugins/{name}/load|unload, /tools
    ├── query.py         # /query, /query-adaptive
    ├── session.py       # /session/*, /cache/*
    └── system.py        # /, /api, /health, /stats, /csrf-token, /security-info
```

### `cli/` — Interactive CLI

```
cli/
├── bootstrap.py         # Interactive setup, logging and cache maintenance
├── commands.py          # Slash-prefixed interactive commands (/help, /export-report, ...)
├── config.py            # Provider defaults, session overrides and config edits
├── context_display.py   # Context/memory status rendering
├── errors.py            # CrawllamaException hierarchy
├── ollama.py            # Model discovery, tag comparison and unloading
├── plugin_commands.py   # Plugin lifecycle and CLI commands
├── providers.py         # Provider metadata and model validation
├── settings_editor.py   # Interactive /settings menu & validators
├── startup_checks.py    # Provider, directory, proxy and Tor startup checks
└── ui.py                # Shared Rich console instance
```

### `core/` — Core Application Modules

```
core/
├── _exports.py                # Load public package exports on demand
├── bootstrap.py               # Shared runtime bootstrap helpers
├── adaptive_hops.py           # Complexity detection & strategy decisions
├── adaptive_integration.py    # AdaptiveQueryProcessor & confidence escalation
├── langgraph_agent.py         # LangGraph MultiHopReasoningAgent
├── decision_markers.py       # Parse model decisions and confidence scores
├── llm_client.py              # Local Ollama client
├── ollama_response.py         # Ollama response decoding and reasoning budgets
├── cloud_llm_client.py        # OpenAI, Anthropic, Groq clients & factory
├── model_registry.py          # Context-window lookup (longest-prefix matching)
├── prompt_budget.py           # Shared pre-flight prompt truncation
├── context_manager.py         # Token counting, chunking & prompt assembly
├── cache.py                   # TTL + LRU JSON cache (sync & atomic async writes)
├── fallback_manager.py        # Provider/model fallback orchestration
├── robustness.py              # Retry decorators & circuit-breaker helpers
├── plugin_manager.py          # Allowlisted, SHA-256-verified plugin manager
├── lazy_loader.py             # Compatibility wrappers for UnifiedLoader
├── registry.py                # Shared services and named factories
├── unified_loader.py          # Unified module & plugin loader
├── report_exporter.py         # Fernet-encrypted MD/TXT report export
├── telemetry.py               # OpenTelemetry-aligned no-op-by-default event sink
├── api_key_manager.py         # Managed API key lifecycle & rotation
├── audit_logger.py            # Rotating 0o600 JSON audit logger
├── csrf_manager.py            # CSRF token management (Redis / in-memory)
├── rbac_manager.py            # Role-based access control (admin/user/read_only)
├── hallu_detect.py            # Compatibility facade for core/hallu/
├── memory_store.py            # Compatibility facade for core/memory/
│
├── agent/                     # Modular SearchAgent package
│   ├── agent.py               # SearchAgent coordinator
│   ├── answers.py             # Answer validation and multi-hop session updates
│   ├── constants.py           # Patterns, operators & refusal messages
│   ├── context_builder.py     # Prompt/context assembly
│   ├── followups.py           # Recent names and follow-up detection
│   ├── intel_flow.py          # Intelligence extraction helpers
│   ├── intents.py             # Memory intent detection and session routing
│   ├── memory_forget.py       # Agent permissions and aliases for memory deletion
│   ├── osint_flow.py          # Query parsing and compliance before analyzer setup
│   ├── result_flow.py         # Numbered result reference handling
│   ├── result_formatting.py   # Search snippets and numbered source lists
│   ├── result_references.py   # Parse numbered lists, ranges and ordinals
│   ├── result_selection.py    # One-based result selection and comparison targets
│   ├── response_cache.py      # Cache rules and replay of numbered sources
│   ├── search_query.py        # Search intent and term normalization
│   ├── session.py             # Session persistence and adaptive retry snapshots
│   ├── session_restore.py     # Validate saved history, results and cached pages
│   ├── source_context.py      # Assemble selected saved sources without fetching pages
│   └── tools_flow.py          # Web tool routing & final answer generation
│
├── hallu/                     # Hallucination detection package
│   ├── detector.py            # HallucinationDetector & factory functions
│   ├── fact_checker.py        # Wikipedia & web fact-checking
│   ├── context_analyzer.py    # Context overlap & contradiction checks
│   ├── result.py              # HallucinationResult dataclass
│   ├── cache.py               # Thread-safe LRU cache
│   └── constants.py           # Default config & patterns
│
├── memory/                    # Persistent OSINT Memory Store package
│   ├── store.py               # MemoryStore core
│   ├── operations.py          # remember_*/forget_*/get_all_* operations
│   ├── persistence.py         # Atomic JSON load/save & corrupt-file recovery
│   ├── sanitization.py        # Normalization (E.164 phones, etc.) & validation
│   ├── quotas.py              # Entry/file-size quota enforcement
│   ├── breach.py              # Breach record storage helpers
│   ├── export.py              # JSON/TXT memory export
│   └── constants.py           # Storage limits & category constants
│
├── health/                    # Health monitoring & GUI test dashboard
│   ├── system_monitor.py      # CPU/RAM/Disk/Network live metrics
│   ├── component_checker.py   # 6-component health checks
│   ├── performance_tracker.py # Latency percentiles (P50/P95/P99) & throughput
│   ├── alert_system.py        # AlertSystem & MetricThresholdRule rules
│   ├── context_usage.py       # Context window usage tracking
│   ├── dashboard.py           # Tkinter GUI test dashboard
│   ├── rich_dashboard.py      # Rich live terminal dashboard
│   ├── test_collector.py      # Pytest test discovery & categorization
│   ├── test_runner.py         # Subprocess pytest runner
│   ├── result_parser.py       # JSON/text pytest output parser
│   ├── integration.py         # @monitored decorators & context managers
│   ├── theme.py               # Dark UI theme
│   └── widgets/               # Custom Tkinter widgets (tree, cards, logs, progress)
│
└── osint/                     # OSINT Intelligence modules
    ├── query_parser.py        # Operator parser (email:, phone:, ip:, domain:, username:, ...)
    ├── query_enhancer.py      # LLM-assisted query variations & entity detection
    ├── email_intel.py         # Email syntax, MX (Tor-safe), disposable & breach checks
    ├── phone_intel.py         # Phone parsing, auto-region & E.164 variations
    ├── ip_intel.py            # IPv4/IPv6 geolocation, ASN, Tor-guarded rDNS, VPN hints
    ├── domain_intel.py        # DNS, WHOIS, SSL & subdomain intelligence
    ├── social_intel.py        # 12-platform username & email profile discovery
    ├── linkedin_api_intel.py  # Optional LinkedIn API integration
    ├── company_intel.py       # Natural-language company OSINT reports
    ├── compliance.py          # Terms acceptance, whole-word blacklist & rate limits
    ├── formatting.py          # Shared OSINT report formatters
    ├── _common.py             # Shared OSINT helpers (incl. Tor-guarded reverse_dns)
    └── sources/               # Modular breach detection sources
        ├── base.py            # BreachSource ABC, BreachResult, SourceHealth
        ├── manager.py         # BreachManager orchestrator & HMAC audit logging
        ├── hibp_source.py     # Have I Been Pwned
        ├── leakcheck_source.py# LeakCheck
        ├── intelx_source.py   # IntelX
        ├── dehashed_source.py # DeHashed
        ├── snusbase_source.py # Snusbase
        ├── github_source.py   # GitHub code search leaks
        ├── local_db_source.py # Local text/SQLite FTS5 breach files
        └── paste_source.py    # Paste monitoring source
```

#### Lazy initialization

Use `get_unified_loader()` to share tool instances and resources within the process.
The registry delegates to the same loader, plugin manager and health accessors as the API.
Calling `GlobalRegistry.clear("system_monitor")` detaches and stops the current monitor.

Concurrent requests for the same tool or resource share one initialization attempt.
The first caller supplies its arguments. Choose distinct resource names for different
configurations. A failed initialization can be retried. Clearing the cache during a
load lets existing callers finish while preventing the old result from being cached.
For a private resource cache, construct `UnifiedLoader(max_cached_resources=4)`.
The default capacity is ten entries. Zero disables retention between calls.

### `arena/` — Model Arena & Regression Harness

```
arena/
├── cli.py / __main__.py  # `python -m arena` CLI (run, compare, judge, tournament, ...)
├── runner.py             # Isolated per-scenario run executor
├── coordinator.py        # Parallel worker coordination
├── worker.py             # JSONL worker protocol
├── schema.py / config.py # Strict Pydantic models & defaults
├── loader.py / store.py  # Scenario/suite loader & atomic 0o700 run store
├── manifest.py           # Reproducibility contract & comparability hashes
├── compare.py            # Before/after diff & CI regression gate
├── judging.py            # Live answer A/B judge orchestration
├── tournament.py         # Multi-profile ranking
├── coverage.py           # Capability-to-scenario coverage gate
├── history.py / drift.py # Longitudinal timelines & drift attribution
├── datasets.py / redact.py / retention.py # Export, PII redaction & cleanup
├── budget.py / statistics.py / report.py / events.py
├── collectors/           # Latency & token usage collectors
├── drivers/              # 12 capability drivers (incl. live_agent)
├── evidence/             # Replay evidence model & network guard
├── scoring/              # Rules, LLM judge, backends & calibration
└── scenarios/            # Checked-in cases/, suites/ & profiles/
```

### `tools/` — Modular Tools

```
tools/
├── web_search.py         # DuckDuckGo / Brave / Serper search with fallback
├── search_ranking.py     # Relevance re-ranking & ranking profiles
├── wiki_lookup.py        # Wikipedia lookup
├── page_reader.py        # Safe HTML fetching & prompt-injection filtering
├── rag.py                # Embedded ChromaDB RAG manager
├── osint_tool.py         # OSINT tool integration & compliance gate
├── osint_formatting.py   # OSINT tool output formatting
├── osint_memory_ops.py   # OSINT memory store tool operations
├── import_breaches.py    # Local breach database importer (SQLite FTS5)
└── tool_registry.py      # Central tool registry & lazy RAG loading
```

### `utils/` — Utilities

```
utils/
├── async_utils.py        # Safe sync-to-async execution helpers
├── cli_input.py          # Interactive input handling
├── datetime_utils.py     # Timezone-aware UTC timestamp helpers
├── domain_blacklist.py   # Compiled hostname blacklist filter
├── injection_detection.py# Prompt-injection detection & sanitization
├── logger.py             # Structured logging & ANSI stripping
├── parallel_search.py    # Concurrent search execution
├── pending_loads.py      # Coordinate concurrent cache misses by key
├── privacy.py            # PII redaction helpers
├── proxy_validator.py    # Proxy & NO_PROXY validation
├── rate_limiter.py       # In-memory token-bucket rate limiter
├── redis_rate_limiter.py # Atomic (WATCH/MULTI) distributed Redis rate limiter
├── redis_utils.py        # Shared Redis connection helper (credential redaction)
├── safe_fetch.py         # SSRF-safe HTTP client (pinned IP, redirect checks, retries)
├── sanitize.py           # Query & output sanitization
├── secure_config.py      # Fernet-encrypted config & API key setup
├── secure_hash.py        # Keyed HMAC hashing (hmac_sha256_hex, pii_log_id)
├── text_cleaner.py       # HTML & text cleaning
├── tor_mode.py           # Global Tor SOCKS5 routing & circuit verification
├── validators.py         # URL, IP, domain & input validators
└── workers.py            # Bounded async iteration and cancellation-safe thread dispatch
```

Async batches preserve input order and limit the number of tasks created. Cancellation
stops pending work. A synchronous function that has already started retains its
worker slot until it exits. `parallel_map` applies a single timeout to the whole
batch, while `ParallelSearchManager` applies its timeout to each dispatched aspect.
Failed or timed-out aspects keep their position with a `None` value. If all workers
time out, remaining aspects are reported as timed out without starting them.

### `tests/` — Test Suite

```
tests/
├── arena/        # Model Arena & judging tests
├── fixtures/     # Shared test fixtures (e.g. sample breach files)
├── integration/  # End-to-end API, search & adaptive integration tests
├── multihop/     # LangGraph multi-hop reasoning tests
├── osint/        # Breach, company, domain, social & general OSINT tests
├── other/        # Health monitoring tests
├── quality/      # Hallucination detection tests
├── robustness/   # Fallback manager & robustness tests
├── security/     # SSRF, CSRF, XSS, RBAC, rate-limiting, prompt-injection, sessions
└── unit/         # Core unit & v1.4.12 regression tests
```

---

## Navigation

- **For Users:** [README.md](../../README.md) → [QUICKSTART.md](../getting-started/QUICKSTART.md)
- **For Developers:** [CONTRIBUTING.md](../../CONTRIBUTING.md) → [docs/README.md](../README.md)
