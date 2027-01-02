<div align="left">
  <h1><img src="assets/logo.ico" alt="CrawlLama Logo" width="56" height="56"> CrawlLama</h1>
</div>

> **Status:** Current | **Version:** v1.4.12 | **Last Updated:** 2027-01-01 | **Last Reviewed:** 2027-01-01

![Version](https://img.shields.io/badge/version-1.4.12-brightgreen)
![Python](https://img.shields.io/badge/python-3.11.5%2B-blue)
![Platforms](https://img.shields.io/badge/platform-Linux%20%7C%20macOS%20%7C%20Windows-lightgrey)
![Tests](https://github.com/arn-c0de/Crawllama/actions/workflows/tests.yml/badge.svg)
![License](https://img.shields.io/badge/license-Non--Commercial-orange)
[![Ask DeepWiki](https://deepwiki.com/badge.svg)](https://deepwiki.com/arn-c0de/Crawllama)

**Local-first AI research agent combining Adaptive Multi-Hop Reasoning, OSINT intelligence, SQLite RAG, Tor mode, and a hardened FastAPI REST server.**

> **Active development:** CrawlLama is under active development. Features, configuration options, APIs and defaults change regularly, and work from a private development repository is merged into this repository at regular intervals. Check the [Changelog](CHANGELOG.md) after updating, and pin a release or commit if you need a stable state.

[Documentation](docs/README.md) · [Quickstart](docs/getting-started/QUICKSTART.md) · [API Guide](docs/guides/API_USAGE.md) · [Tor Mode](docs/guides/TOR_MODE.md) · [Config Reference](docs/guides/CONFIG_REFERENCE.md) · [Model Arena](docs/guides/ARENA.md) · [Security](.github/SECURITY.md) · [Changelog](CHANGELOG.md)

---

## Why CrawlLama?

CrawlLama runs LLM inference locally via **Ollama** by default (with optional **OpenAI**, **Anthropic**, and **Groq** cloud backends), pairs it with multi-provider web search (`ddgs`, Brave, Serper) and embedded **SQLite RAG**, and routes every query through an **Adaptive Agent Hopping** layer:

```mermaid
flowchart LR
    U["User (CLI / REST API)"] --> R["Query Router & Compliance"]
    R -->|OSINT Operators / Company Intent| O["OSINT Suite (Email, Phone, IP, Domain, Social, Company)"]
    R -->|General / Research Query| A["Adaptive Hopping System"]
    A -->|LOW| S1["SearchAgent (Direct)"]
    A -->|MID / Search Intent| S2["SearchAgent + Web / Wiki / RAG"]
    A -->|HIGH / Escalated| MH["LangGraph MultiHopAgent (up to 5 hops)"]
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

Prerequisites: **Git**, **Ollama** ([ollama.com](https://ollama.com)) and [`uv`](https://docs.astral.sh/uv/) 0.9.8 or newer, which also provides **Python 3.11.5+**.

```bash
# 1. With uv on PATH, clone and run setup to sync .venv, create configuration and install the launcher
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

# Or with optional extras. Name all you want in one command; uv removes the others
uv sync --extra api        # FastAPI + Uvicorn server
uv sync --extra osint      # phonenumbers, dnspython, ...
uv sync --extra openai     # OpenAI SDK + httpx[socks] (also: anthropic, groq)
uv sync --extra linkedin   # Optional LinkedIn API (Python 3.12+, review LinkedIn ToS)
uv sync --extra testing    # pytest suite + pytest-json-report
uv sync --extra all        # All common runtime extras (excludes linkedin and testing)

uv run --no-sync python scripts/init_env.py   # creates .env with generated secrets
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
| **MCP Server** | Web search, page/PDF reading, Wikipedia, local documents and OSINT lookups as tools for Claude Code and other MCP clients | [MCP_SERVER.md](docs/guides/MCP_SERVER.md) |
| **Adaptive & Multi-Hop Agents** | Automatic `LOW / MID / HIGH` complexity routing, explicit search-intent floor (EN+DE), confidence escalation, resource-aware degradation, and 6-node LangGraph multi-hop reasoning | [ADAPTIVE_HOPS.md](docs/guides/ADAPTIVE_HOPS.md), [LANGGRAPH_GUIDE.md](docs/guides/LANGGRAPH_GUIDE.md) |
| **OSINT Intelligence Suite** | Email + modular breach sources (`core/osint/sources/`), Phone (E.164, 11-country auto-region), IP (geolocation, ASN, Tor-guarded rDNS, VPN hints), Domain (DNS records, hosting location, port 443 check), 12-platform Social, and natural-language Company Intelligence | [OSINT_USAGE.md](docs/osint/OSINT_USAGE.md), [COMPANY_INTELLIGENCE.md](docs/osint/COMPANY_INTELLIGENCE.md) |
| **Search, RAG & Memory** | DuckDuckGo + Brave/Serper fallback, own SearXNG instance, PDF reading, regional/language targeting (`country:`, `lang:`, `region:`), ranking profiles (`auto`, `balanced`, `strict_factual`, `osint`), embedded SQLite RAG with weighted hybrid search, and persistent JSON OSINT memory | [SEARCH_IMPROVEMENTS.md](docs/guides/SEARCH_IMPROVEMENTS.md), [RAG_ANALYSIS.md](docs/guides/RAG_ANALYSIS.md) |
| **Security & Anonymity** | Global fail-closed **Tor Mode** (`socks5h://`, remote DNS), SSRF-hardened `SafeFetcher` (IP-pinned + per-hop redirect checks), prompt-injection defense, Fernet-encrypted report exports (`/export-report`), allowlisted SHA-256-verified plugins, and hardened FastAPI RBAC/CSRF/audit logging | [TOR_MODE.md](docs/guides/TOR_MODE.md), [api-security-guide.md](docs/security/api-security-guide.md), [EXPORT_REPORT.md](docs/guides/EXPORT_REPORT.md) |
| **Monitoring & Model Arena** | Rich live system monitor (`--monitor`), Tkinter GUI test dashboard (`--tests`), deterministic CI regression suites (`smoke`, `capabilities`), and live answer A/B evaluation (`answers` suite + `arena judge`) | [HEALTH_MONITORING.md](docs/health/HEALTH_MONITORING.md), [ARENA.md](docs/guides/ARENA.md) |
| **Multi-Provider LLMs** | Local Ollama (`qwen3:8b`, `qwen3:4b`, `deepseek-r1:8b`, `llama3.1:8b`) plus optional OpenAI, Anthropic, and Groq switchable live via `/settings` | [CLOUD_LLM_INTEGRATION.md](docs/guides/CLOUD_LLM_INTEGRATION.md), [CLI_PROVIDER_SELECTION.md](docs/guides/CLI_PROVIDER_SELECTION.md) |

#### Web UI
![CrawlLama web UI: an answer with numbered citations and the sources panel](images/screenshots/web-ui.png)

Start it with `./run_api.sh` (Windows: `run_api.bat`) and open the address it prints, `http://localhost:8000` by default.

<details>
<summary><strong>More screenshots (Web UI start page, CLI, Live Health Monitor & Test Dashboard GUI)</strong></summary>

#### Web UI: Start Page
![Web UI start page](images/screenshots/web-ui-start.png)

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
| `--stats` | Show agent statistics and exit |
| `--clear-cache` | Clear cache and exit |
| `--stop` | Unload the configured Ollama model from RAM/VRAM and exit (Ollama keeps running) |
| `--setup-keys` | Interactive setup for the Serper, Brave and OpenAI API keys |

**Interactive mode:**

- **Commands** start with `/`, for example `/help`, `/settings`, `/model [name]`, `/status`, `/clear`, `/export-report md|txt` and `/exit`. `/` lists all of them and Tab completes names. Text without a slash is always a query.
- **Memory and OSINT** are typed without a slash: `remember email:...`, `recall`, `forget email:...`, and the operators `email:`, `phone:`, `ip:`, `domain:`, `username:`, `site:`.
- **Search results** are picked by number after a web search: `source 2`, `sources 1, 3 and 5`, `compare source 1 and 2` (German: `quelle 2`). `sources 1, 3: your question` answers a question from these pages only. In the web UI, select them in the panel on the right. See [QUICKSTART.md](docs/getting-started/QUICKSTART.md#working-with-search-results-sources).

### REST API (`FastAPI`)

```bash
./run_api.sh        # Windows: run_api.bat  (docs at http://localhost:8000/docs; --no-ui turns the web UI off)

curl -X POST http://localhost:8000/query-adaptive \
  -H "X-API-Key: $CRAWLLAMA_API_KEY" \
  -H "Content-Type: application/json" \
  -d '{"query": "Compare Python vs JavaScript for web development"}'
```

- **Auth & Security:** `X-API-Key` header, per-principal isolated sessions (`api/sessions.py`), 3-tier RBAC (`admin` / `user` / `read_only`), CSRF tokens (`POST /csrf-token`) on all write endpoints, Redis rate limiting with in-memory fallback, and rotating, owner-only JSON audit logs. `RATE_LIMIT_SECRET` must be set (setup generates it).
- **Full Endpoint Reference:** [docs/guides/API_USAGE.md](docs/guides/API_USAGE.md) & [docs/security/api-security-guide.md](docs/security/api-security-guide.md).

### Health Dashboard

```bash
./scripts/health-dashboard.sh                       # Interactive launcher menu (Windows: scripts\health-dashboard.bat)
uv run python scripts/health-dashboard.py --monitor # Live Rich terminal monitor (Ctrl+C to exit)
uv run python scripts/health-dashboard.py --tests   # Tkinter GUI test dashboard
```

### Testing & Model Arena

```bash
# Combined screening gate: pytest first, then deterministic arena (validate -> coverage -> smoke -> capabilities)
./scripts/full-screening.sh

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

## Documentation

[docs/README.md](docs/README.md) lists every document with its status and review date. Good starting points: [Installation](docs/getting-started/INSTALLATION.md) · [First Steps](docs/getting-started/QUICKSTART.md) · [API Usage](docs/guides/API_USAGE.md) · [OSINT Usage](docs/osint/OSINT_USAGE.md) · [Plugin Tutorial](docs/guides/PLUGIN_TUTORIAL.md)

---

## Technology Stack

| Layer | Technologies |
|-------|--------------|
| **LLM & Orchestration** | Ollama (default), optional OpenAI / Anthropic / Groq, LangGraph, Adaptive Hopping |
| **Search & RAG** | `ddgs`, Brave Search API, Serper API, Wikipedia, local SQLite vector index (MiniLM/ONNX) |
| **Web & API** | FastAPI, Uvicorn, `requests` + `SafeFetcher`, `aiohttp`, `pysocks` / `aiohttp-socks` (Tor), BeautifulSoup4 + `html5lib` |
| **State & Security** | JSON session & OSINT memory store, optional Redis (rate limiting / RBAC / CSRF), `cryptography` (Fernet), keyed HMAC |
| **CLI, Health & QA** | `rich`, `psutil`, Tkinter GUI dashboard, `pytest` suite, Model Arena (`python -m arena`), GitHub Actions + `ruff` + Bandit |

---

## Roadmap

- [x] **Company History** — website changes from Wayback Machine versions ([guide](docs/osint/COMPANY_HISTORY.md))
- [ ] **GraphQL API** & Kubernetes deployment manifests
- [ ] **Redis cache backend** for multi-worker deployments
- [ ] **Voice interface**

---

## Legal, Privacy & License

- **Ethical Scraping & OSINT:** Respects `robots.txt`, per-domain rate limits, and whole-word compliance blacklists. Users are solely responsible for complying with applicable laws and platform terms of service.
- **License (Non-Commercial):** Free for personal use, education, research, and non-commercial modification/sharing. Commercial use, sale, or integration into paid products is prohibited — see [LICENSE](LICENSE) and [LICENSE_INFO.md](docs/LICENSE_INFO.md).

---

## Contributing & Support

- **Contributing:** See [CONTRIBUTING.md](.github/CONTRIBUTING.md) and [CODE_OF_CONDUCT.md](.github/CODE_OF_CONDUCT.md).
- **Bugs & Features:** [GitHub Issues](https://github.com/arn-c0de/Crawllama/issues)
- **Security Disclosures:** [SECURITY.md](.github/SECURITY.md) / [GitHub Security Advisories](https://github.com/arn-c0de/Crawllama/security/advisories)
- **Contact:** [arn-c0de@protonmail.com](mailto:arn-c0de@protonmail.com)
