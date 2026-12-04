<div align="left">
 <h1> <img src="logo.ico" alt="CrawlLama Logo" width="64" height="64"> CrawlLama</h1>
</div>

> **Status:** Current | **Version:** v1.4.12 | **Last Updated:** 2026-12-04 | **Last Reviewed:** 2026-12-04

![Python Version](https://img.shields.io/badge/python-3.11.5%2B-blue)
![Platform](https://img.shields.io/badge/platform-Windows-lightblue)
![Platform](https://img.shields.io/badge/platform-Linux-lightgrey)
![License](https://img.shields.io/badge/license-Non--Commercial-orange)
![Status](https://img.shields.io/badge/status-Active-success)
[![Ask DeepWiki](https://deepwiki.com/badge.svg)](https://deepwiki.com/arn-c0de/Crawllama)

[Documentation](docs/README.md) | [Quickstart](docs/getting-started/QUICKSTART.md) | [API Guide](docs/guides/API_USAGE.md) | [Tor Mode](docs/guides/TOR_MODE.md) | [Config Reference](docs/guides/CONFIG_REFERENCE.md) | [Security](SECURITY.md) | [Changelog](CHANGELOG.md)

[Project Website](https://arn-c0de.github.io/Crawllama/)

**AI Research Agent with OSINT and Multi-Hop Reasoning** 
Current Version: `1.4.12` (Logic Fixes & Refactor)
New in `1.4.8`: [Company Intelligence Developer Documentation](docs/osint/COMPANY_INTELLIGENCE.md)

## Table of Contents

- [Overview](#overview)
- [Features](#features)
- [Images](#images)
- [Quickstart](#quickstart)
- [Installation](#installation)
- [Usage](#usage)
- [REST API](#rest-api)
- [CLI Commands and Options](#cli-commands-and-options)
- [Project Structure](#project-structure)
- [Configuration](#configuration)
- [Testing](#testing)
- [Plugin Development](#plugin-development)
- [Technology Stack](#technology-stack)
- [Documentation](#documentation)
- [Roadmap](#roadmap)
- [Performance](#performance)
- [Legal Notices](#legal-notices)
- [Troubleshooting](#troubleshooting)
- [Support and Community](#support-and-community)
- [Contributing](#contributing)
- [License](#license)
- [Credits](#credits)
- [Further Documentation](#further-documentation)

---

## Overview

A locally-capable AI research agent with advanced intelligence features (local processing requires a local LLM backend such as Ollama; cloud-based LLM APIs like Claude or OpenAI are **not** local):
- OSINT module: email, phone, and IP intelligence; social media analysis; advanced search operators
- Multi-hop reasoning using LangGraph for complex queries
- Adaptive agent selection based on query complexity (low/mid/high)
- REST API with FastAPI for integration
- Plugin system for extensibility
- Performance optimizations with large context support and asynchronous execution

## Features

### Core features

- **Adaptive agent hopping system** – Automatic agent selection based on query complexity (low/mid/high), confidence-based escalation, and resource-aware adaptation (NEW v1.4.4)
- **UI settings for adaptive report** – Toggle the Adaptive Intelligence Report directly from the interactive settings menu (NEW v1.4.4)
- **Multi-hop reasoning** – LangGraph-based agent with a multi-step workflow (Router → Search → Analyze → Follow-Up → Synthesize → Critique)
- **Restart command** – Restart the agent without exiting the program
- **Parallelization** – Multi-aspect searches using thread pools for improved performance
- **Performance optimizations** – 16k context support for RTX 3080; async and parallel processing
- **Multi-source web search** – DuckDuckGo, Brave Search, Serper API with fallback
- **Wikipedia integration** – Dedicated Wikipedia search (German/English)
- **Advanced RAG system** – Batch processing, multi-query and hybrid search ([RAG Analysis](docs/guides/RAG_ANALYSIS.md))
- **Intelligent caching** – TTL-based with hash keys, LRU eviction, and a configurable max size (500MB)
- **Tool orchestration** – Automatic tool selection via LLM
- **Interactive settings menu** – Live configuration of LLM, search, RAG and OSINT
- **Context usage tracker** – Real-time token usage monitoring using tiktoken
- **Health monitoring dashboard** – Interactive system monitoring with a rich UI
- **Lazy-loading** – On-demand loading for tools and plugins
- **Async operations** – Parallel HTTP requests with aiohttp
- **Resource monitoring** – RAM usage, performance tracking, and automated garbage collection
- **FastAPI REST API** – 40+ endpoints with auto-documentation (`/query`, `/plugins`, `/stats`, `/health`) (see `app.py`)
- **Plugin system** – Dynamic loading and unloading of plugins
- **Enhanced CLI** – Rich formatting and Markdown output
- **Setup scripts** – `setup.bat`, `setup.sh` with auto-configuration
- Optional cloud LLM support (note: using cloud APIs such as Claude or OpenAI means data is sent to external servers and is **not** processed locally)

### OSINT features

- **Advanced search operators** – `site:`, `inurl:`, `intext:`, `filetype:`, `email:`, `phone:`, `ip:`
- **Email intelligence** – Validation, MX records, disposable detection, and variations
- **Phone intelligence** – Validation, carrier lookup, country detection, and formatting
- **Persistent memory store** – Survives `/clear`; stores emails, phones, IPs, usernames, domains and notes
- **Memory store CRUD** – Full CRUD functionality with `forget` command
- **Batch processing** – Analyze multiple emails or phones simultaneously with summary statistics
- **IP intelligence** – IPv4/IPv6 analysis, geolocation, ISP/ASN info, Tor-guarded reverse DNS, cloud-range prefix matching and VPN/proxy hints
- **Social intelligence** – Supports 12 platforms (GitHub, LinkedIn, Twitter, Instagram, Facebook, YouTube, Reddit, Pinterest, TikTok, Twitch, Telegram, Discord)
- **AI query enhancement** – Query variations, operator suggestions, entity detection and auto-type detection
- **Compliance module** – Rate limiting, terms of use, audit logging and robots.txt compliance
- **Privacy protection** – Ethical scraping, usage tracking; no API keys required
- **Safesearch quality filter** – Configurable result quality (off/moderate/strict)

### Security & performance

- **Code quality** – Refactored, focused methods for better maintainability
- **Accurate token counting** – tiktoken integration for precise token counts
- **Intelligent retry logic** – Tenacity-based retries with exponential backoff
- **Rate limiting** – 1 request/second and robots.txt checks
- **Fallback system** – Automatic fallbacks for API failures
- **Secure config** – Encrypted API key storage
- **Output validation** – Sanitization of LLM outputs
- **Domain blacklist** – Protection against unwanted domains
- **RTX 3080 optimization** – 16k context support (qwen3:8b), increased cache sizes
- **Windows console compatibility** – ASCII output and UTF-8 encoding for robust CLI experience (NEW v1.4.4)
- **Clear-all command** – Instantly reset session, cache, and memory from the CLI (NEW v1.4.4)
- **Tor mode** – Optionally route all outbound web traffic (crawling, search, OSINT, cloud LLM calls) through a Tor SOCKS5 proxy with a fail-fast startup check and DNS-leak prevention (see [Tor Mode](#tor-mode-anonymous-fetching))
- **Local operation** – LLM processing happens locally **only when using a local backend such as Ollama**. When using cloud-based APIs (e.g., Claude, OpenAI), queries are sent to external servers and are **not** processed locally. Web searches and data fetching always require internet access regardless of the LLM backend. For enhanced privacy, we recommend using a VPN or proxy.

## Images

### Health Dashboard - Live System Monitor
Real-time monitoring with rich terminal UI displaying system metrics, component health, and performance tracking.

![Health Dashboard](images/screenshots/health.png)

### Interactive CLI Interface
CrawlLama's adaptive intelligence system with automatic agent selection and interactive commands.

![CLI Interface](images/screenshots/main.png)

### Test Dashboard GUI
Tkinter-based test management interface with automatic test detection and real-time progress tracking.

![Test Dashboard](images/screenshots/test-dashboard.png)

## Quickstart

## Installation

> **Important — Keep dependencies up to date:**
> Dependencies are managed with [uv](https://docs.astral.sh/uv/) via [`pyproject.toml`](pyproject.toml) and [`uv.lock`](uv.lock). If you are using a pre-built / downloaded package release (zip/tar), always install dependencies from the **latest `pyproject.toml`/`uv.lock` in this repository** rather than any bundled copy.
> Package versions are updated regularly to address security vulnerabilities and compatibility issues.
> ```bash
> uv sync
> ```
> Always fetch the current files from the repository before installing to ensure you have the latest, secure package versions.

**Windows:**
1. Download Crawllama
2. Extract to any folder (e.g., `C:\Crawllama`)
3. Install Ollama from [ollama.ai/download](https://ollama.ai/download)
4. Start Ollama and load model:
 ```cmd
 ollama serve
 ollama pull qwen3:8b
 ```
5. In the Crawllama folder:
 ```cmd
 setup.bat
 run.bat
 ```

**Linux/macOS:**
1. Download and extract:
 ```bash
 wget https://github.com/arn-c0de/Crawllama/archive/refs/heads/main.zip
 unzip main.zip
 cd Crawllama-main
 ```
2. Install Ollama:
 ```bash
 curl -fsSL https://ollama.ai/install.sh | sh
 ollama serve &
 ollama pull qwen3:8b
 ```
3. Setup and start:
 ```bash
 chmod +x setup.sh run.sh
 ./setup.sh
 ./run.sh
 ```

---

### Option 1: Setup Scripts (Recommended for Git Installation)

**Windows:**
```cmd
setup.bat
```

**Linux/macOS:**
```bash
chmod +x setup.sh
./setup.sh
```

Note: After the initial setup, you must select at least one LLM model during setup. If a model is already installed, you can skip this step—otherwise, selection is required to avoid errors in the test program.

The setup script:
- Checks Python version (3.11+)
- Creates virtual environment
- Lets you select features and LLM models to install (core is always installed)
- Installs all selected dependencies
- Creates necessary directories
- Copies `.env.example` to `.env`
- Checks Ollama status

Note for initial installation:

When running `uv sync` for the first time, installing all dependencies—especially packages like `chromadb` and its ONNX runtime and scientific libraries—may take **5–10 minutes** (or longer, depending on connection and hardware). Please wait until the process completes; afterward, the virtual environment is ready for use.

Note on disk space: After installation (including `venv`), the project typically requires about **1.2–1.5 GB** of free disk space (v1.4: ~1.23 GB). This value may vary significantly depending on the operating system, Python packages (e.g., larger PyTorch/CUDA wheels), and additional models. Plan for ample additional space if storage is limited.

Model download sizes (approximate):

- `qwen3:4b` — ~**2–4 GB** (depending on format/quantization)
- `qwen3:8b` — ~**5–12 GB**
- `deepseek-r1:8b` — ~**5–10 GB**
- `llama3.1:8b` — ~**5–9 GB**
- `mistral:7b` — ~**4–8 GB**
- `phi3:14b` — ~**8–20+ GB**

Note: Model sizes vary significantly depending on the provider, format (FP16, INT8 quantization, etc.), and additional assets. Quantized models (e.g., INT8) can significantly reduce size, while FP32/FP16 or models with additional tokenizer/vocab files require more space. Plan for sufficient additional storage if using larger models or multiple models simultaneously.

### Option 2: Manual Installation

**Prerequisites:**
- Python 3.11.5+ ([python.org](https://www.python.org/downloads/))
- Git ([git-scm.com](https://git-scm.com/downloads))
- Ollama ([ollama.ai/download](https://ollama.ai/download))

**Windows - Step by Step:**

```cmd
# 1. Clone repository
git clone https://github.com/arn-c0de/Crawllama.git
cd Crawllama

# 2. Install dependencies with uv (creates the virtual environment, takes 5-10 min)
uv sync

# 3. Create directories
mkdir data\cache data\embeddings data\history logs plugins

# 4. Configuration
copy .env.example .env
notepad .env # Optional: Add API keys

# 5. Start Ollama (separate terminal)
ollama serve

# 6. Load model (separate terminal)
ollama pull qwen3:8b

# 7. Start Crawllama (interactive mode starts when no question is given)
uv run python main.py
```

**Linux/macOS - Step by Step:**

```bash
# 1. Clone repository
git clone https://github.com/arn-c0de/Crawllama.git
cd Crawllama

# 2. Install dependencies with uv (creates the virtual environment, takes 5-10 min)
uv sync

# 3. Create directories
mkdir -p data/cache data/embeddings data/history logs plugins

# 4. Configuration
cp .env.example .env
nano .env # Optional: Add API keys

# 5. Install and start Ollama
curl -fsSL https://ollama.ai/install.sh | sh
ollama serve &

# 6. Load model
ollama pull qwen3:8b

# 7. Start Crawllama (interactive mode starts when no question is given)
uv run python main.py
```

**Troubleshooting Installation:**

| Problem | Solution |
|---------|--------|
| `python not found` | Install `uv` (manages Python 3.11.5+ automatically) or install Python 3.11.5+: [python.org](https://www.python.org/downloads/) |
| `uv sync` fails | Check network access and run `uv sync` again (or `./setup.sh` / `setup.bat`) |
| `ollama: command not found` | Install Ollama: [ollama.ai/download](https://ollama.ai/download) |
| `Connection refused` (Ollama) | Start Ollama: `ollama serve` |
| `ModuleNotFoundError` | Run via `uv run python main.py` or activate `.venv` (`.venv\Scripts\activate` on Win / `source .venv/bin/activate` on Linux) |
| Disk space full | Ensure at least 5 GB free for `.venv` + model |

---

### Option 3: Git Clone (Quick Installation)

```bash
# 1. Clone
git clone https://github.com/arn-c0de/Crawllama.git
cd Crawllama

# 2. Dependencies (uv creates the virtual environment)
uv sync

# 3. Directories
mkdir -p data/cache data/embeddings data/history logs plugins

# 4. Config
cp .env.example .env
```

### Ollama Setup

```bash
# Install Ollama
curl -fsSL https://ollama.ai/install.sh | sh # Linux/macOS
# or from https://ollama.ai/download # Windows

# Start Ollama
ollama serve

# Load model
ollama pull qwen3:8b
# Alternative: qwen3:4b, deepseek-r1:8b, llama3.1:8b, mistral:7b
```

## Usage

> **Note:** 
> The first start may take significantly longer than subsequent starts! 
> Initialization, dependency installation, and model downloads may take several minutes, depending on hardware and internet connection. 
> After the first successful start, all subsequent starts are significantly faster.

### 1. CLI - Interactive Mode

```bash
# Interactive mode starts automatically when no question is given
python main.py

# Or with setup script
run.bat # Windows
./run.sh # Linux/macOS
```

```
╭──────────────────────────────────────────────────────────────╮
│ CrawlLama - Local Search and Response Agent │
│ Commands (slash-prefixed): │
│ /clear - Reset session (history + cache) │
│ /clear-cache - Clear cache only │
│ /save - Manually save session │
│ /load - Reload session │
│ /stats - Display statistics │
│ /status - Show context usage │
│ /settings - Show/edit settings │
│ /restart - Restart agent (reload config) │
│ /exit, /quit - Exit │
╰──────────────────────────────────────────────────────────────╯

 What is Machine Learning?
```

**New Commands:**

- `/status` - Shows token usage and available context capacity
 ```
 /status

 Context Usage Tracker
 ┏━━━━━━━━━━━━━━━━━━━┳━━━━━━━━━━━┳━━━━━━━━━━━┓
 ┃ Source ┃ Tokens ┃ Share ┃
 ┡━━━━━━━━━━━━━━━━━━━╇━━━━━━━━━━━╇━━━━━━━━━━━┩
 │ Conversation │ 850 │ 8.5% │
 │ Search Results │ 320 │ 3.2% │
 │ Total Used │ 1,170 │ 11.7% │
 │ Available │ 8,830 │ 88.3% │
 │ Maximum │ 10,000 │ 100% │
 └───────────────────┴───────────┴───────────┘
 ```

- `/settings` - Interactive configuration editor
 ```
 /settings

 Displays all settings and allows:
 • Category selection (llm, search, rag, cache, osint, all)
 • Change LLM model (qwen3:8b, deepseek-r1:8b, etc.)
 • Adjust temperature (0.0-1.0)
 • Configure max tokens (now 16,000 for RTX 3080+)
 • Change search region (de-de, us-en, wt-wt)
 • Configure OSINT max results & rate limits
 • Enable/disable RAG
 • Enable/disable cache
 • Save changes directly to config.json
 • Auto-restart after saving (optional)
 ```

- `/restart` - Restart agent
 ```
 /restart

 • Reloads config.json
 • Fully reinitializes agent
 • Optional session preservation
 • No session interruption
 ```

### 2. Health Monitoring Dashboard

```bash
# Windows
health-dashboard.bat

# Linux/macOS
python health-dashboard.py
```

The dashboard displays:
- System health (CPU, RAM, disk, network)
- Component status (LLM, cache, RAG, tools)
- Performance metrics (response times)
- Alerts (top 5 active alerts)
- Auto-refresh (every 2 seconds)

Interactive commands:
- `r` - Refresh (manual)
- `c` - Clear error log
- `t` - Run component tests
- `q` - Quit

### 3. How does intelligent search work?

The agent automatically decides **when and how** to search:

#### Automatic decision
```
 Who is the current German Chancellor?

1. LLM analyzes: "Requires current info" 
2. Agent performs web search
3. LLM processes search results
4. Agent delivers up-to-date response
```

#### Search operators for targeted searches

**OSINT Search Operators:**
```bash
# Domain-specific search
 site:github.com machine learning

# Email Intelligence
 email:john.doe@company.com

# Phone Intelligence
 phone:"+49 151 12345678"

# IP Intelligence (NEW!)
 ip:8.8.8.8
 192.168.1.1 # Auto-detects as IP

# Social Media Intelligence (12 Platforms; use username: or @handle)
 username:elonmusk
 @microsoft

# File format search
 site:example.com filetype:pdf

# URL filter
 inurl:documentation python

# Text in content
 intext:"contact email" site:example.com
```

**Combined Searches:**
```bash
# Multiple operators
 site:linkedin.com inurl:profile "software engineer"

# Exclusion with minus
 python programming -java

# OR conjunction
 site:github.com OR site:gitlab.com "machine learning"
```

See **[OSINT Usage Guide](docs/osint/OSINT_USAGE.md)** for all features.

### 4. CLI - Direct Queries

```bash
# Standard query (agent decides automatically if web search is needed)
python main.py "What is Python?"

# Multi-Hop Reasoning (auto-selected by the adaptive system for complex queries)
python main.py "Compare Python and JavaScript for web development"

# Offline mode (no web search, only LLM knowledge)
python main.py --no-web "Explain photosynthesis"

# OSINT search with search operators
python main.py "site:github.com python projects"
python main.py "email:contact@example.com"

# With specific model
python main.py --model llama3.1:8b "Who discovered Einstein?"
```

### 5. FastAPI Server

```bash
# Start server
python app.py

# Or with starter scripts
run_api.bat # Windows
./run_api.sh # Linux/macOS

# Or manually
uvicorn app:app --host 0.0.0.0 --port 8000
```

**API Documentation:** http://localhost:8000/docs

**Available Endpoints:**

**Query & Reasoning:**
- `POST /query` - Execute standard or multi-hop queries
- `POST /query-adaptive` - Adaptive query (automatic agent/complexity selection)
- `POST /osint/query` - OSINT queries with operators (email:, phone:, ip:, etc.)
- `POST /osint/company` - Company-focused OSINT query (name, country, region, language)

**Memory Store (CRUD):**
- `GET /memory` - Retrieve all stored entries
- `POST /memory/remember` - Store value (`email`, `phone`, `ip`, `username`, `domain`, `note`; requires `user` role + CSRF)
- `GET /memory/recall/{category}` - Retrieve category (`emails`, `phones`, `ips`, `notes`, etc.)
- `DELETE /memory/forget` - Delete individual values, categories, or everything (requires `user` role + CSRF)
- `GET /memory/stats` - Memory store statistics

**Session Management (Per-Principal Isolated):**
- `POST /session/clear` - Reset principal session (`user` role + CSRF)
- `POST /session/save` - Save principal session (`user` role + CSRF)
- `POST /session/load` - Load principal session (`user` role + CSRF)

**Cache:**
- `POST /cache/clear` - Clear cache (`user` role + CSRF)
- `GET /cache/stats` - Cache statistics

**Configuration:**
- `GET /config` - Retrieve current configuration (redacted; `admin` role required)
- `PATCH /config` - Modify configuration (`admin` role + CSRF required)
- `GET /context/status` - Token usage & context status

**Plugins & Tools:**
- `GET /plugins` - List available plugins
- `POST /plugins/{name}/load` - Load allowlisted, SHA-256-verified plugin (`admin` role + CSRF)
- `POST /plugins/{name}/unload` - Unload plugin (`admin` role + CSRF)
- `GET /tools` - List available tools

**System:**
- `GET /api` - API information (name, version, links)
- `GET /health` - Health check (agent, monitoring, components)
- `GET /stats` - System statistics (agent stats, resources, performance)
- `GET /security-info` - Security configuration (rate limits, features)

**Security & Administration:**
- `POST /csrf-token` - Fetch a CSRF token (required for state-changing requests outside DEV_MODE)
- `POST /admin/roles/assign`, `GET /admin/roles/list`, `DELETE /admin/roles/revoke`, `GET /admin/roles/stats` - RBAC role management (admin only)
- `GET /admin/roles/me` - Show your own role and permissions
- `GET /admin/audit/logs`, `GET /admin/audit/stats` - Query audit logs and statistics (admin only)
- `POST /admin/api-keys/generate` - Generate a new API key (admin only)
- `POST /admin/api-keys/rotate`, `GET /admin/api-keys/list`, `DELETE /admin/api-keys/revoke/{key_id}` - Manage your own API keys
- `GET /dev/api-key` - Retrieve the auto-generated key (DEV_MODE + loopback only)

**API Security (v1.4.2+):**

The API is protected by default with multiple security features:

- **API Key Authentication** - X-API-Key header required
- **Rate Limiting** - Per-endpoint limits (e.g. `/query` 10/min, `/search` 20/min, default 60/min) plus a global per-key limit of 60 requests/minute (configurable via `RATE_LIMIT`)
- **Input Validation** - Pydantic-based validation
- **Query Sanitization** - Protection against injection attacks
- **Request Logging** - All requests are logged
- **CORS Protection** - Configurable origins
- **Trusted Host Middleware** - Host header validation
- **CSRF Protection** - `X-CSRF-Token` header required for state-changing requests (obtain via `POST /csrf-token`) (v1.4.10+)
- **Role-Based Access Control (RBAC)** - Admin role required for `/admin/*` endpoints and plugin load/unload (v1.4.10+)
- **Audit Logging** - Security events recorded and queryable via `/admin/audit/logs` and `/admin/audit/stats` (v1.4.10+)
- **API Key Management** - Generate, rotate, list, and revoke keys via `/admin/api-keys/*` (v1.4.10+)

**Setup:**
```bash
# 1. Set API key in .env
CRAWLLAMA_API_KEY=your_secure_api_key_min_32_chars

# 2. For local development (without API key)
CRAWLLAMA_DEV_MODE=true

# 3. Adjust rate limit (optional)
RATE_LIMIT=100

# 4. Configure CORS origins (optional)
ALLOWED_ORIGINS=http://localhost:3000,http://localhost:8080
```

**Usage with API Key:**
```bash
# With API key header
curl -X POST http://localhost:8000/query \
 -H "Content-Type: application/json" \
 -H "X-API-Key: your_api_key_here" \
 -d '{"query": "test"}'

# Or in dev mode (without API key)
export CRAWLLAMA_DEV_MODE=true
python app.py
```

**Example Requests:**

```bash
# Standard query (agent uses web search automatically if needed)
curl -X POST http://localhost:8000/query \
 -H "Content-Type: application/json" \
 -d '{
 "query": "What is Machine Learning?",
 "use_multihop": false
 }'

# Multi-hop query (for complex analyses)
curl -X POST http://localhost:8000/query \
 -H "Content-Type: application/json" \
 -d '{
 "query": "Compare Python and JavaScript",
 "use_multihop": true,
 "max_hops": 3
 }'

# OSINT search with search operators
curl -X POST http://localhost:8000/query \
 -H "Content-Type: application/json" \
 -d '{
 "query": "site:github.com python machine-learning",
 "use_multihop": false
 }'

# Retrieve statistics
curl http://localhost:8000/stats

# List plugins
curl http://localhost:8000/plugins

# Load plugin
curl -X POST http://localhost:8000/plugins/example_plugin/load
```

## CLI Commands and Options

### Basic Options
| Option | Description |
|--------|--------------|
| `--no-web` | Offline mode (no web search) |
| `--debug` | Enable debug mode |
| `--model MODEL` | Override LLM model (e.g. `qwen3:8b`, `gpt-4o-mini`) |
| `--config PATH` | Path to configuration file (default: config.json) |
| `--stats` | Show agent statistics and exit |
| `--clear-cache` | Clear cache and exit |
| `--setup-keys` | Interactive setup for API keys |

> **Note:** Running `python main.py` with no question starts interactive mode automatically; pass a question as a positional argument for a direct query.

### Interactive Commands

Built-in commands are **slash-prefixed** — type them with a leading `/` (e.g. `/settings`). Bare keywords without a slash are treated as normal queries.

| Command | Description |
|--------|--------------|
| `/exit`, `/quit` | Exit program |
| `/clear` | Reset session (history + cache) |
| `/clear-cache` | Clear cache only |
| `/clear-memory`, `/memory-clear` | Clear memory store only |
| `/clear-all` | Clear session, cache and memory |
| `/save` | Manually save session |
| `/load` | Reload session |
| `/export`, `/export-memory` | Export memory store to file (JSON + TXT) |
| `/export-report [md\|txt]` | Export last report as Markdown or plain text |
| `/stats` | Display statistics |
| `/status` | Show context usage |
| `/settings` | Show/edit settings |
| `/restart` | Restart agent (reload config) |
| `/help`, `/hilfe`, `/?` | Show help |

> **Tip:** Memory operators (`remember email:...`, `recall emails`, `forget email:...`), OSINT operators (`email:`, `ip:`, `username:`, `site:`, ...) and the context-only prefix (`< question` answers from conversation history without a web search) are entered as regular queries (no slash) — see the in-app `/help` for the full list.

## REST API

CrawlLama provides a complete REST API for integration into custom applications.

### Start API Server

**Windows:**
```cmd
run_api.bat
```

**Linux/macOS:**
```bash
./run_api.sh
```

Or manually:
```bash
uvicorn app:app --host 0.0.0.0 --port 8000
```

### Quickstart

**1. Start API Server**
```bash
run_api.bat
```

**2. Open API Documentation**
- Interactive Docs: http://localhost:8000/docs
- ReDoc: http://localhost:8000/redoc

**3. Send Query**
```bash
curl -X POST http://localhost:8000/query \
 -H "X-API-Key: your-key" \
 -H "Content-Type: application/json" \
 -d '{"query": "What is Python?", "use_tools": false}'
```

### Key Endpoints

- `POST /query` - Execute queries (with/without web search, multi-hop)
- `GET /health` - Health check
- `GET /stats` - System statistics
- `POST /memory/remember` - Store data (OSINT)
- `GET /memory/recall/{category}` - Retrieve data
- `GET /plugins` - Manage plugins
- `POST /cache/clear` - Clear cache

### Authentication

Set API key in `.env`:
```bash
CRAWLLAMA_API_KEY=your-secret-key-here
```

Or for testing:
```bash
CRAWLLAMA_DEV_MODE=true
```

### Full Documentation

[API Usage Guide](docs/guides/API_USAGE.md) - Complete API documentation with examples

## Project Structure

 The complete and up-to-date project structure can be found here: [docs/development/PROJECT_STRUCTURE.md](docs/development/PROJECT_STRUCTURE.md)

## Configuration

### config.json

```json
{
 "llm": {
 "base_url": "http://127.0.0.1:11434",
 "model": "qwen3:8b",
 "temperature": 0.7,
 "max_tokens": 2048,
 "stream": true
 },
 "search": {
 "provider": "duckduckgo",
 "max_results": 25,
 "timeout": 10
 },
 "rag": {
 "enabled": true,
 "embedding_model": "nomic-embed-text",
 "chunk_size": 500,
 "chunk_overlap": 50,
 "top_k": 10
 },
 "cache": {
 "enabled": true,
 "ttl_hours": 24,
 "max_size_mb": 500,
 "clear_on_startup": false
 },
 "osint": {
 "max_results": 25,
 "email_search_limit": 50,
 "phone_search_limit": 50,
 "general_osint_limit": 100
 },
 "plugins": {
 "example_plugin": {
 "enabled": false,
 "sha256": "<plugin-file-sha256>"
 }
 },
 "security": {
 "warn_external_requests": true,
 "allowed_domains": [],
 "max_context_length": 6000
 },
 "tor": {
 "enabled": false,
 "socks_host": "127.0.0.1",
 "socks_port": 9050
 }
}
```

**Recommended `max_tokens` Settings:**

| GPU/Hardware | Recommended max_tokens | Model |
|-------------|----------------------|--------|
| RTX 3080+ (10GB+) | 10,000 - 16,000 | qwen3:8b, deepseek-r1:8b |
| RTX 3060/3070 (8GB) | 6,000 - 8,000 | qwen3:4b, llama3.1:8b |
| CPU Only | 2,000 - 4,000 | qwen3:4b |

**Tip:** Use the `/status` command to monitor your token usage in real-time!

### .env (Optional)

```bash
# API Keys (optional)
BRAVE_API_KEY=your_brave_api_key
SERPER_API_KEY=your_serper_api_key

# Proxy (optional)
HTTP_PROXY=http://proxy:port
HTTPS_PROXY=https://proxy:port

# Tor mode (optional) — overrides the "tor" section in config.json
TOR_MODE=1
TOR_SOCKS_HOST=127.0.0.1
TOR_SOCKS_PORT=9050
```

### Tor Mode (Anonymous Fetching)

With Tor mode enabled, **every** outbound web request — crawler page fetches,
web/news search, OSINT lookups, robots.txt checks and cloud LLM calls — is
routed through a Tor SOCKS5 proxy. Enable it via `TOR_MODE=1` (env) or
`"tor": {"enabled": true}` in `config.json`.

```bash
# 1. Install and start Tor (provides a SOCKS5 proxy on 127.0.0.1:9050)
sudo apt install tor && sudo systemctl start tor   # Linux
brew install tor && brew services start tor        # macOS

# 2. Run CrawlLama with Tor mode
TOR_MODE=1 python main.py "your query"
```

Behavior and guarantees:

- **Fail fast:** on startup the Tor circuit is verified via
  `check.torproject.org`. If Tor is unreachable or traffic does not exit
  through Tor, the application refuses to start — it never falls back to a
  direct connection.
- **No DNS leaks:** hostnames are resolved at the Tor exit (`socks5h` /
  remote DNS); local DNS lookups (SSRF pre-resolution, reverse DNS) are
  skipped while Tor mode is active.
- **Local services stay reachable:** loopback and private-network targets
  (e.g. a local Ollama server) bypass Tor — that traffic never leaves your
  machine or LAN, and Tor cannot route to it anyway.
- With Tor mode off, behavior is completely unchanged.

> Note: Tor adds noticeable latency and some sites block Tor exit nodes —
> expect slower fetches and occasional refusals. See [Tor Mode Guide](docs/guides/TOR_MODE.md) for full setup, API and troubleshooting details.

## Testing

### Full screening (tests + arena in one gate)

`full-screening.sh` merges the two testing layers: it runs the **pytest suite
first** (unit correctness of every tool), and only if that is green does the
**arena** begin (validate → capability-coverage gate → smoke → capabilities
suites) for a complete behavioural screening. See the
[Model Arena guide](docs/guides/ARENA.md).

```bash
./full-screening.sh                 # pytest + deterministic arena screening
./full-screening.sh --live          # also run the live tool suite (web/page/wiki/RAG)
./full-screening.sh --profile arena/scenarios/profiles/ollama-llama31-8b.json
```

### pytest only

```bash
# All tests
pytest tests/ -v

# With coverage
pytest --cov=core --cov=tools --cov=utils tests/

# Specific tests
pytest tests/multihop/test_multihop_reasoning.py -v
pytest tests/robustness/test_fallback_manager.py -v

# With debug output
pytest tests/ -v --log-cli-level=INFO
```

## Plugin Development

### Creating a Simple Plugin

```python
# plugins/my_plugin.py

from core.plugin_manager import Plugin, PluginMetadata

class MyPlugin(Plugin):
 def get_metadata(self) -> PluginMetadata:
 return PluginMetadata(
 name="MyPlugin",
 version="1.0.0",
 description="My custom plugin",
 author="Your Name",
 dependencies=[]
 )

 def get_tools(self):
 return [self.my_tool]

 def my_tool(self, input: str) -> str:
 return f"Processed: {input}"
```

**See:** [Plugin Tutorial](docs/guides/PLUGIN_TUTORIAL.md) for details

## Technology Stack

### Core
- **LLM**: Ollama (`qwen3:8b`, `qwen3:4b`, `deepseek-r1:8b`, `llama3.1:8b`, `mistral:7b`) + optional OpenAI / Anthropic / Groq
- **Orchestration**: LangGraph (Multi-Hop Reasoning) + Adaptive Hopping System
- **Web Search**: `ddgs` (DuckDuckGo), Brave Search API, Serper API
- **RAG**: Embedded ChromaDB (`PersistentClient`)

### Backend
- **API**: FastAPI + Uvicorn (modular `api/` package)
- **Sessions & State**: Per-principal isolated API sessions (`api/sessions.py`), JSON CLI session (`data/session.json`), optional Redis for distributed rate limiting / RBAC / CSRF
- **Async**: `aiohttp`, `aiohttp-socks`, `asyncio`
- **Monitoring**: `psutil`, `rich`

### Utils
- **HTML Parsing**: `beautifulsoup4`, `html5lib`
- **CLI**: `rich`
- **Retry**: `tenacity`
- **Security**: `cryptography` (Fernet), keyed HMAC (`utils/secure_hash.py`), `pysocks` (Tor)

### Development
- **Tests**: `pytest`, `pytest-mock`, `pytest-cov`, `pytest-asyncio`, `pytest-timeout`, `pytest-json-report` + Model Arena (`python -m arena`)
- **CI/CD**: GitHub Actions (`.github/workflows/`)

## Documentation

### User Guides
- [Installation Guide](docs/getting-started/INSTALLATION.md) - Detailed installation
- [LangGraph Guide](docs/guides/LANGGRAPH_GUIDE.md) - Multi-hop reasoning
- [Plugin Tutorial](docs/guides/PLUGIN_TUTORIAL.md) - Plugin development
- [Health Monitoring](docs/health/HEALTH_MONITORING.md) - System monitoring

### Developer Docs
- [Project Structure](docs/development/PROJECT_STRUCTURE.md) - Project overview
- `docs/development/RELEASE_PROCESS.md` - Release workflow (planned/maintainer note)
- Tests - See `tests/` for examples

### API Documentation
- Swagger UI: http://localhost:8000/docs
- ReDoc: http://localhost:8000/redoc

## Roadmap

### Phase 1: Core (Completed)
- Ollama integration
- Web search (DuckDuckGo)
- Tool orchestration
- Basic RAG & caching
- CLI with Rich

### Phase 2: Robustness (Completed)
- Fallback system
- Retry logic with tenacity
- Rate limiting & robots.txt
- Domain blacklist
- Safe fetch with proxy support
- Multi-source web search
- Comprehensive tests (80%+ coverage)

### Phase 3: Intelligence (Completed - v1.1)
- Multi-Hop Reasoning with LangGraph
- RAG optimizations (batch, multi-query, hybrid)
- Parallelization (ThreadPoolExecutor)
- Lazy-loading for tools/plugins
- Async HTTP operations
- RAM & performance monitoring

### Phase 4: Production (Completed - v1.1)
- FastAPI REST API
- Multi-user support (SQLite)
- Plugin system
- Enhanced CLI
- Setup scripts (Windows/Linux)
- Systemd service
- Comprehensive documentation

### Phase 5: Future (Planned)
- [ ] GUI (Streamlit/Gradio)
- [ ] GraphQL API
- [ ] Redis cache for production
- [ ] Kubernetes deployment
- [ ] Monitoring dashboard
- [ ] Multi-language support
- [ ] Voice interface

## Contributing

Contributions are welcome!

**Development Workflow:**
1. Fork the repository
2. Create a feature branch (`git checkout -b feature/amazing-feature`)
3. Commit your changes (`git commit -m 'Add amazing feature'`)
4. Push to the branch (`git push origin feature/amazing-feature`)
5. Create a pull request

**Coding Standards:**
- PEP8 compliant
- Use type hints
- Docstrings for all functions
- Tests for new features

## Performance

### Benchmarks (on i7-8700K, 32GB RAM)

| Operation | Average | Notes |
|-----------|--------------|----------|
| Standard Query | 2-5s | Without web search |
| Query with Web Search | 5-10s | 3-5 results |
| Multi-Hop (3 Hops) | 15-30s | Complex |
| RAG Search | <1s | 5 results |
| API Request | <100ms | Without tools |

### Resources

- **RAM**: 200-500 MB (standard), 500-800 MB (with RAG)
- **CPU**: 10-30% (idle), 50-80% (active)
- **Disk**: ~100 MB (code), variable (cache/embeddings)

## Legal Notices

### Web Scraping
- Respects `robots.txt`
- Rate limiting (1 req/s default)
- Identifiable user agent
- Users are responsible for compliance with local laws

### Data Privacy
- Data is processed locally **only when using a local LLM backend (e.g., Ollama)**
- When using cloud-based LLM APIs (e.g., Claude, OpenAI, Gemini), your queries are sent to external servers — **local processing is not guaranteed in this case**
- No cloud services used by default
- Full control over logs/cache
- Session data stored locally (`data/session.json` in CLI; per-principal isolated sessions in the API); API keys and report exports stored encrypted with Fernet

### API Keys
- Brave Search API: [brave.com/search/api](https://brave.com/search/api)
- Serper API: [serper.dev](https://serper.dev)

## Troubleshooting

### Ollama not reachable
```bash
# Check status
curl http://127.0.0.1:11434/api/tags

# Start Ollama
ollama serve
```

### Import errors
```bash
# Reinstall dependencies
uv sync

# Or re-run setup
./setup.sh # or setup.bat
```

### ChromaDB errors
```bash
# Delete embeddings
rm -rf data/embeddings/

# Restart
python main.py
```

### API rate limits

The REST API enforces per-endpoint rate limits (e.g. `/query`: 10 req/min, `/search`: 20 req/min,
`/osint/query`: 5 req/min). Set `RATE_LIMIT_SECRET` in `.env` for consistent rate limiting across
restarts (and `REDIS_URL` to share limits across processes):
```bash
# .env
RATE_LIMIT_SECRET=your-long-random-secret
REDIS_URL=redis://localhost:6379/0
```

## Support and Community

- **Issues**: [GitHub Issues](https://github.com/arn-c0de/Crawllama/issues)
- **Support**: [crawllama.support@protonmail.com](mailto:crawllama.support@protonmail.com)
- **Direct Contact**: [arn-c0de@protonmail.com](mailto:arn-c0de@protonmail.com)
- **Security/Leaks**: [crawllama.support@protonmail.com](mailto:crawllama.support@protonmail.com) (encrypted via Proton Mail)

## License

**Crawllama License (Non-Commercial)** - Free for use and development, but no commercial sale allowed.

**Allowed:**
- Personal use
- Education & research
- Modification & sharing (non-commercial)
- Contributions to the project

**Not Allowed:**
- Sale of the software
- Commercial use
- Integration into paid products

See [LICENSE](LICENSE) for full details.

## Credits

Built with:
- [Ollama](https://ollama.ai) - Local LLMs
- [LangGraph](https://github.com/langchain-ai/langgraph) - Agent orchestration
- [FastAPI](https://fastapi.tiangolo.com) - REST API
- [ChromaDB](https://www.trychroma.com) - Vector database
- [Rich](https://github.com/Textualize/rich) - Terminal formatting

## Further Documentation

- **[Documentation Overview](docs/README.md)**
- **Quickstart & Installation**
 - [QUICKSTART.md](docs/getting-started/QUICKSTART.md) – 5-minute quickstart
 - [INSTALLATION.md](docs/getting-started/INSTALLATION.md) – Detailed installation
- **Feature Guides**
  - [ADAPTIVE_HOPS.md](docs/guides/ADAPTIVE_HOPS.md) – Adaptive Agent Hopping
  - [API_USAGE.md](docs/guides/API_USAGE.md) – REST API Reference
  - [ARENA.md](docs/guides/ARENA.md) – Model Arena & Live Answer A/B
  - [CONFIG_REFERENCE.md](docs/guides/CONFIG_REFERENCE.md) – Full `config.json` & `.env` Reference
  - [TOR_MODE.md](docs/guides/TOR_MODE.md) – Global Tor SOCKS5 Mode
  - [LANGGRAPH_GUIDE.md](docs/guides/LANGGRAPH_GUIDE.md) – Multi-Hop Reasoning
  - [OSINT_USAGE.md](docs/osint/OSINT_USAGE.md) – OSINT Features
  - [OSINT_CONTEXT_USAGE.md](docs/osint/OSINT_CONTEXT_USAGE.md) – OSINT Context Usage
  - [SOCIAL_INTELLIGENCE.md](docs/osint/SOCIAL_INTELLIGENCE.md) – Social Intelligence
  - [COMPANY_INTELLIGENCE.md](docs/osint/COMPANY_INTELLIGENCE.md) – Company Intelligence
  - [PLUGIN_TUTORIAL.md](docs/guides/PLUGIN_TUTORIAL.md) – Plugin Development
  - [HALLUCINATION_DETECTION.md](docs/guides/HALLUCINATION_DETECTION.md) – Hallucination Detection
  - [SEARCH_IMPROVEMENTS.md](docs/guides/SEARCH_IMPROVEMENTS.md) – Search Fallback & Ranking
  - [SEARCH_LIMITATIONS.md](docs/guides/SEARCH_LIMITATIONS.md) – Search Limitations
- **Health Monitoring**
  - [HEALTH_MONITORING.md](docs/health/HEALTH_MONITORING.md) – Health System
  - [HEALTH_DASHBOARD.md](docs/health/HEALTH_DASHBOARD.md) – Dashboard Usage
  - [HEALTH_FEATURES.md](docs/health/HEALTH_FEATURES.md) – Available Features
  - [DASHBOARD_STARTER.md](docs/health/DASHBOARD_STARTER.md) – Dashboard Starter
- **Development & Security**
  - [PROJECT_STRUCTURE.md](docs/development/PROJECT_STRUCTURE.md) – Project Structure
  - [api-security-guide.md](docs/security/api-security-guide.md) – API Security Hardening
  - [SECRET_LEAK_RESPONSE.md](docs/security/SECRET_LEAK_RESPONSE.md) – Secret Leak Response Plan
  - [SECURITY_AUDIT_2026-07-23.md](docs/SECURITY_AUDIT_2026-07-23.md) – Security Audit Report
