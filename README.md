<div align="left">
  <h1><img src="logo.ico" alt="CrawlLama Logo" width="56" height="56"> CrawlLama</h1>
</div>

> **Status:** Current | **Version:** v1.4.12 | **Last Updated:** 2026-12-04 | **Last Reviewed:** 2026-12-04

![Version](https://img.shields.io/badge/version-1.4.12-brightgreen)
![Python](https://img.shields.io/badge/python-3.11.5%2B-blue)
![Platforms](https://img.shields.io/badge/platform-Linux%20%7C%20macOS%20%7C%20Windows-lightgrey)
![Tests](https://github.com/arn-c0de/Crawllama/actions/workflows/tests.yml/badge.svg)
![License](https://img.shields.io/badge/license-Non--Commercial-orange)
[![Ask DeepWiki](https://deepwiki.com/badge.svg)](https://deepwiki.com/arn-c0de/Crawllama)

**Local-first AI research agent combining Adaptive Multi-Hop Reasoning, OSINT intelligence, ChromaDB RAG, Tor mode, and a hardened FastAPI REST server.**

> **Active development:** CrawlLama is under active development. Features, configuration options, APIs and defaults change regularly, and work from a private development repository is merged into this repository at regular intervals. Check the [Changelog](CHANGELOG.md) after updating, and pin a release or commit if you need a stable state.

[Documentation](docs/README.md) · [Quickstart](docs/getting-started/QUICKSTART.md) · [API Guide](docs/guides/API_USAGE.md) · [Tor Mode](docs/guides/TOR_MODE.md) · [Config Reference](docs/guides/CONFIG_REFERENCE.md) · [Model Arena](docs/guides/ARENA.md) · [Security](SECURITY.md) · [Changelog](CHANGELOG.md)

---

## Why CrawlLama?

CrawlLama runs LLM inference locally via **Ollama** by default (with optional **OpenAI**, **Anthropic**, and **Groq** cloud backends), pairs it with multi-provider web search (`ddgs`, Brave, Serper) and embedded **ChromaDB RAG**, and routes every query through an **Adaptive Agent Hopping** layer:

```mermaid
flowchart LR
    U["User (CLI / REST API)"] --> R["Query Router & Compliance"]
    R -->|OSINT Operators / Company Intent| O["OSINT Suite (Email, Phone, IP, Domain, Social, Company)"]
    R -->|General / Research Query| A["Adaptive Hopping System"]
    A -->|LOW| S1["SearchAgent (Direct)"]
    A -->|MID / Search Intent| S2["SearchAgent + Web / Wiki / RAG"]
    A -->|HIGH / Escalated| MH["LangGraph MultiHopAgent (1-5 Hops)"]
    O --> E["SafeFetcher / Optional Tor SOCKS5"]
    S2 --> E
    MH --> E
    S1 --> L["Ollama (Local) or Cloud LLM"]
    S2 --> L
    MH --> L
```

> **Privacy note:** LLM processing is local **only** when using a local backend such as Ollama. Outbound web search and OSINT lookups always access the internet; enable [Tor Mode](docs/guides/TOR_MODE.md) (`TOR_MODE=1`) to route all outbound traffic through Tor with fail-closed circuit verification and DNS-leak prevention.

---

## Quick Start (3 Steps)

Prerequisites: **Git**, **Ollama** ([ollama.com](https://ollama.com)), and **Python 3.11.5+** (managed automatically by [`uv`](https://docs.astral.sh/uv/)).

```bash
# 1. Clone and run setup (installs uv, syncs .venv, creates .env & config.json, installs `crawllama` launcher)
git clone https://github.com/arn-c0de/Crawllama.git
cd Crawllama
./setup.sh          # Windows: setup.bat

# 2. Ollama usually already runs as a background service (check: curl http://127.0.0.1:11434/api/tags).
#    If not, start it in a second terminal with `ollama serve`. Then pull the default model:
ollama pull qwen3:8b

# 3. Start interactive mode
./run.sh            # Windows: run.bat  (or `crawllama` from any directory)
```

<details>
<summary><strong>Manual installation with <code>uv</code> & optional feature extras</strong></summary>

```bash
# Core runtime (Ollama, search, RAG, OSINT core, Tor SOCKS)
uv sync

# Add optional extras as needed
uv sync --extra api        # FastAPI + Uvicorn server
uv sync --extra osint      # phonenumbers, dnspython, ...
uv sync --extra openai     # OpenAI SDK + httpx[socks] (also: anthropic, groq)
uv sync --extra linkedin   # Optional LinkedIn API (Python 3.12+, review LinkedIn ToS)
uv sync --extra testing    # pytest suite + pytest-json-report
uv sync --extra all        # All common runtime extras (excludes linkedin)

cp .env.example .env
cp config/config.json.example config.json
uv run python main.py
```

For full platform instructions, disk space estimates, and troubleshooting, see [INSTALLATION.md](docs/getting-started/INSTALLATION.md) and [QUICKSTART.md](docs/getting-started/QUICKSTART.md).

</details>

> **Ollama on another host, port, Docker or WSL?** Set `llm.base_url` (and `llm.model`) in `config.json`. See [Installation § 8](docs/getting-started/INSTALLATION.md#8-ollama-on-another-host-port-docker-or-wsl). Model recommendations with RAM needs: [Installation § 9](docs/getting-started/INSTALLATION.md#9-choosing-a-model). Web search and RAG need no extra setup.

---

## Key Capabilities

| Area | Highlights | Docs |
|------|------------|------|
| **Adaptive & Multi-Hop Agents** | Automatic `LOW / MID / HIGH` complexity routing, explicit search-intent floor (EN+DE), confidence escalation, resource-aware degradation, and 6-node LangGraph multi-hop reasoning | [ADAPTIVE_HOPS.md](docs/guides/ADAPTIVE_HOPS.md), [LANGGRAPH_GUIDE.md](docs/guides/LANGGRAPH_GUIDE.md) |
| **OSINT Intelligence Suite** | Email + modular breach sources (`core/osint/sources/`), Phone (E.164, 11-country auto-region), IP (geolocation, ASN, Tor-guarded rDNS, VPN hints), Domain (DNS/WHOIS/SSL), 12-platform Social, and natural-language Company Intelligence | [OSINT_USAGE.md](docs/osint/OSINT_USAGE.md), [COMPANY_INTELLIGENCE.md](docs/osint/COMPANY_INTELLIGENCE.md) |
| **Search, RAG & Memory** | DuckDuckGo + Brave/Serper fallback, regional/language targeting (`country:`, `lang:`, `region:`), ranking profiles (`auto`, `balanced`, `strict_factual`, `osint`), embedded ChromaDB RAG with weighted hybrid search, and persistent JSON OSINT memory | [SEARCH_IMPROVEMENTS.md](docs/guides/SEARCH_IMPROVEMENTS.md), [RAG_ANALYSIS.md](docs/guides/RAG_ANALYSIS.md) |
| **Security & Anonymity** | Global fail-closed **Tor Mode** (`socks5h://`, remote DNS), SSRF-hardened `SafeFetcher` (IP-pinned + per-hop redirect checks), prompt-injection defense, Fernet-encrypted report exports (`/export-report`), allowlisted SHA-256-verified plugins, and hardened FastAPI RBAC/CSRF/audit logging | [TOR_MODE.md](docs/guides/TOR_MODE.md), [api-security-guide.md](docs/security/api-security-guide.md), [EXPORT_REPORT.md](docs/guides/EXPORT_REPORT.md) |
| **Monitoring & Model Arena** | Rich live system monitor (`--monitor`), Tkinter GUI test dashboard (`--tests`), deterministic CI regression suites (`smoke`, `capabilities`), and live answer A/B evaluation (`answers` suite + `arena judge`) | [HEALTH_MONITORING.md](docs/health/HEALTH_MONITORING.md), [ARENA.md](docs/guides/ARENA.md) |
| **Multi-Provider LLMs** | Local Ollama (`qwen3:8b`, `qwen3:4b`, `deepseek-r1:8b`, `llama3.1:8b`) plus optional OpenAI, Anthropic, and Groq switchable live via `/settings` | [CLOUD_LLM_INTEGRATION.md](docs/guides/CLOUD_LLM_INTEGRATION.md), [CLI_PROVIDER_SELECTION.md](docs/guides/CLI_PROVIDER_SELECTION.md) |

<details>
<summary><strong>Screenshots (CLI, Live Health Monitor & Test Dashboard GUI)</strong></summary>

#### Interactive CLI
![CLI Interface](images/screenshots/main.png)

#### Health Dashboard — Live System Monitor
![Health Dashboard](images/screenshots/health.png)

#### Test Dashboard GUI
![Test Dashboard](images/screenshots/test-dashboard.png)

</details>

---

## Usage Overview

### CLI & Direct Queries

```bash
# Interactive mode (no positional query)
./run.sh

# Direct query (adaptive routing picks SearchAgent or MultiHop automatically)
./run.sh "Compare Python and Rust for CLI tooling"

# Disable web search / model override / Tor mode
./run.sh --no-web "Explain photosynthesis"
./run.sh --model qwen3:4b "Quick summary of HTTP/3"
TOR_MODE=1 ./run.sh "Check latest privacy news"

# OSINT operators
./run.sh "email:contact@example.com"
./run.sh "ip:8.8.8.8"
./run.sh "username:octocat"
./run.sh "analyse company Siemens AG country:DE"
```

**CLI Flags** (`python main.py --help`):

| Flag | Description |
|------|-------------|
| `--config PATH` | Path to configuration file (default: `config.json`) |
| `--no-web` | Disable search tools and multi-hop routing. A configured cloud model still uses the network. |
| `--model MODEL` | Override LLM model (e.g. `qwen3:8b`, `gpt-4o-mini`) |
| `--debug` | Enable debug logging |
| `--stats` | Print agent statistics and exit |
| `--clear-cache` | Clear cache and exit |
| `--stop` | Unload the configured Ollama model from RAM/VRAM and exit (Ollama keeps running) |
| `--setup-keys` | Interactive encrypted API key setup |

**Interactive Slash Commands:** Built-in commands require a leading `/` (`/help`, `/settings`, `/stats`, `/status`, `/model [name]`, `/plugins`, `/clear`, `/clear-cache`, `/clear-memory`, `/clear-all`, `/save`, `/load`, `/export`, `/export-report md|txt`, `/restart`, `/exit`). Tab completes command names; a mistyped single-word command (`/hlep`) gets a "did you mean" hint. Bare keywords are treated as regular queries. Memory (`remember`, `recall`, `forget`) and OSINT operators (`email:`, `phone:`, `ip:`, `domain:`, `username:`, `site:`) are entered without a slash. After a web search, pick results by number: `source 2`, `sources 1, 3 and 5`, `compare source 1 and 2` (German: `quelle 2`). See [QUICKSTART.md](docs/getting-started/QUICKSTART.md#working-with-search-results-sources).

### REST API (`FastAPI`)

```bash
./run_api.sh        # Windows: run_api.bat  (docs at http://localhost:8000/docs)
```

```bash
curl -X POST http://localhost:8000/query-adaptive \
  -H "X-API-Key: $CRAWLLAMA_API_KEY" \
  -H "Content-Type: application/json" \
  -d '{"query": "Compare Python vs JavaScript for web development"}'
```

- **Auth & Security:** `X-API-Key` header, per-principal isolated sessions (`api/sessions.py`), 3-tier RBAC (`admin` / `user` / `read_only`), CSRF tokens (`POST /csrf-token`) on all write endpoints, atomic Redis rate limiting with in-memory fallback, and rotating `0o600` JSON audit logs.
- **Full Endpoint Reference:** [docs/guides/API_USAGE.md](docs/guides/API_USAGE.md) & [docs/security/api-security-guide.md](docs/security/api-security-guide.md).

### Health Dashboard

```bash
./health-dashboard.sh                       # Interactive launcher menu (Windows: health-dashboard.bat)
uv run python health-dashboard.py --monitor # Live Rich terminal monitor (Ctrl+C to exit)
uv run python health-dashboard.py --tests   # Tkinter GUI test dashboard
```

### Testing & Model Arena

```bash
# Combined screening gate: pytest first, then deterministic arena (validate -> coverage -> smoke -> capabilities)
./full-screening.sh

# Run pytest directly
uv run pytest tests/ -q

# Live answer A/B evaluation with offline LLM judge
uv run python -m arena run --suite answers --profile arena/scenarios/profiles/ollama-llama31-8b.json
uv run python -m arena judge --before <run_a> --after <run_b> --gate
```

---

## Configuration & Project Layout

- **Runtime settings:** `config.json` (template: [`config/config.json.example`](config/config.json.example)) — edit directly, via `/settings`, or via `PATCH /config` (admin).
- **Secrets & server env vars:** `.env` (template: [`.env.example`](.env.example)) — never committed to Git.
- **Full schema & env reference:** [docs/guides/CONFIG_REFERENCE.md](docs/guides/CONFIG_REFERENCE.md).
- **Full repository & module map:** [docs/development/PROJECT_STRUCTURE.md](docs/development/PROJECT_STRUCTURE.md).

---

## Documentation Hub

Every page under `docs/` carries a standardized `Status | Version | Last Updated | Last Reviewed` header so you can immediately see what is current vs. planned or historical.

- **Index:** [docs/README.md](docs/README.md) — complete categorized documentation overview
- **Getting Started:** [INSTALLATION.md](docs/getting-started/INSTALLATION.md) · [QUICKSTART.md](docs/getting-started/QUICKSTART.md) · [CONFIG_SETUP.md](docs/getting-started/CONFIG_SETUP.md) · [ADAPTIVE_HOPS_QUICKSTART.md](docs/getting-started/ADAPTIVE_HOPS_QUICKSTART.md)
- **Guides:** [ADAPTIVE_HOPS.md](docs/guides/ADAPTIVE_HOPS.md) · [API_USAGE.md](docs/guides/API_USAGE.md) · [ARENA.md](docs/guides/ARENA.md) · [CONFIG_REFERENCE.md](docs/guides/CONFIG_REFERENCE.md) · [TOR_MODE.md](docs/guides/TOR_MODE.md) · [CLOUD_LLM_INTEGRATION.md](docs/guides/CLOUD_LLM_INTEGRATION.md) · [EXPORT_REPORT.md](docs/guides/EXPORT_REPORT.md) · [HALLUCINATION_DETECTION.md](docs/guides/HALLUCINATION_DETECTION.md) · [LANGGRAPH_GUIDE.md](docs/guides/LANGGRAPH_GUIDE.md) · [PLUGIN_TUTORIAL.md](docs/guides/PLUGIN_TUTORIAL.md) · [RAG_ANALYSIS.md](docs/guides/RAG_ANALYSIS.md) · [SEARCH_IMPROVEMENTS.md](docs/guides/SEARCH_IMPROVEMENTS.md) · [SEARCH_LIMITATIONS.md](docs/guides/SEARCH_LIMITATIONS.md)
- **OSINT:** [OSINT_USAGE.md](docs/osint/OSINT_USAGE.md) · [OSINT_CONTEXT_USAGE.md](docs/osint/OSINT_CONTEXT_USAGE.md) · [COMPANY_INTELLIGENCE.md](docs/osint/COMPANY_INTELLIGENCE.md) · [SOCIAL_INTELLIGENCE.md](docs/osint/SOCIAL_INTELLIGENCE.md) · [PHONE_INTELLIGENCE.md](docs/osint/PHONE_INTELLIGENCE.md) · [COMPANY_HISTORY_PLAN.md](docs/osint/COMPANY_HISTORY_PLAN.md)
- **Health & Security:** [HEALTH_MONITORING.md](docs/health/HEALTH_MONITORING.md) · [HEALTH_DASHBOARD.md](docs/health/HEALTH_DASHBOARD.md) · [api-security-guide.md](docs/security/api-security-guide.md) · [SECRET_LEAK_RESPONSE.md](docs/security/SECRET_LEAK_RESPONSE.md) · [SECURITY_AUDIT_2026-07-23.md](docs/SECURITY_AUDIT_2026-07-23.md)

---

## Technology Stack

| Layer | Technologies |
|-------|--------------|
| **LLM & Orchestration** | Ollama (default), optional OpenAI / Anthropic / Groq, LangGraph, Adaptive Hopping |
| **Search & RAG** | `ddgs`, Brave Search API, Serper API, Wikipedia, embedded ChromaDB (`PersistentClient`) |
| **Web & API** | FastAPI, Uvicorn, `requests` + `SafeFetcher`, `aiohttp`, `pysocks` / `aiohttp-socks` (Tor), BeautifulSoup4 + `html5lib` |
| **State & Security** | JSON session & OSINT memory store, optional Redis (rate limiting / RBAC / CSRF), `cryptography` (Fernet), keyed HMAC |
| **CLI, Health & QA** | `rich`, `psutil`, Tkinter GUI dashboard, `pytest` suite, Model Arena (`python -m arena`), GitHub Actions + `ruff` + Bandit |

---

## Roadmap

- [ ] **Company History Intelligence** — Wayback Machine change timelines ([design plan](docs/osint/COMPANY_HISTORY_PLAN.md))
- [ ] **Web / Desktop GUI** (Streamlit / Gradio)
- [ ] **GraphQL API** & Kubernetes deployment manifests
- [ ] **Redis cache backend** for multi-worker deployments
- [ ] **Voice interface**

---

## Legal, Privacy & License

- **Ethical Scraping & OSINT:** Respects `robots.txt`, per-domain rate limits, and whole-word compliance blacklists. Users are solely responsible for complying with applicable laws and platform terms of service.
- **License (Non-Commercial):** Free for personal use, education, research, and non-commercial modification/sharing. Commercial use, sale, or integration into paid products is prohibited — see [LICENSE](LICENSE) and [LICENSE_INFO.md](LICENSE_INFO.md).

---

## Contributing & Support

- **Contributing:** See [CONTRIBUTING.md](CONTRIBUTING.md) and [CODE_OF_CONDUCT.md](CODE_OF_CONDUCT.md).
- **Bugs & Features:** [GitHub Issues](https://github.com/arn-c0de/Crawllama/issues)
- **Security Disclosures:** [SECURITY.md](SECURITY.md) / [GitHub Security Advisories](https://github.com/arn-c0de/Crawllama/security/advisories)
- **Contact:** [arn-c0de@protonmail.com](mailto:arn-c0de@protonmail.com)
