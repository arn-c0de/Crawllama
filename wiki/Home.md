# CrawlLama Wiki

> **Status:** Current | **Version:** v1.4.12 | **Last Updated:** 2027-01-01 | **Last Reviewed:** 2027-01-01

CrawlLama is a local AI research agent for multi-step web research and Open Source Intelligence (OSINT). It runs local Large Language Models (LLMs) through Ollama; cloud providers are optional.

---

## Introduction

CrawlLama is made for researchers, developers and security professionals:
- **Multi-step reasoning:** splits complex questions into several searches.
- **OSINT:** dedicated modules for email, phone, IP, domain, social media and company analysis.
- **Privacy:** with Ollama, all LLM processing stays on your machine. Web searches and OSINT lookups go to external services; with a cloud provider, questions and context go to that provider too.
- **Tor mode (optional):** routes all outbound web traffic (crawling, search, OSINT lookups, cloud LLM calls) through a Tor SOCKS5 proxy and prevents DNS leaks.

Use the OSINT features only for lawful purposes such as security research, journalism or due diligence, not for stalking, harassment or unauthorized surveillance.

## Architecture

- **Agents:** a standard search agent and a LangGraph agent for multi-hop research; the Adaptive System selects one per query.
- **Tools:** web search (DuckDuckGo, Brave, Serper), Wikipedia, page reader, local documents and OSINT modules.
- **Plugins:** add tools and commands without changing the core.

See the [Architecture Overview](Architecture-Overview.md).

## Key Features

### Adaptive Intelligence
The Adaptive System rates each query as low, mid or high complexity and selects the agent and the number of search steps. If the answer confidence is low, it escalates to a stronger agent.

### Multi-Hop Reasoning
The LangGraph agent works in cycles:
1. **Search** the web for the question.
2. **Analyze** whether the information is complete.
3. **Follow up** with a more specific search if something is missing.
4. **Synthesize** the answer from all sources.
5. **Critique** the answer and search again if it is not good enough.

### OSINT Intelligence Suite
- **Email:** syntax and MX check, disposable-address detection and breach sources such as HIBP, LeakCheck and IntelX.
- **Phone:** carrier and region, international normalization (`+` and `00` prefixes) and detection of national formats from 11 countries.
- **IP and domain:** geolocation, ISP/ASN, reverse DNS, cloud and VPN/proxy hints, DNS and SSL port checks.
- **Social media:** profile search on 12 platforms (`username:` or `@handle`), optionally the LinkedIn API.
- **Company:** reports from a plain question, including official domain selection.
- **Search operators:** `site:`, `inurl:`, `intext:`, `intitle:`, `filetype:`, `country:`, `lang:`, `region:` and `-term`.

In Tor mode, local DNS lookups (MX, DNS records, reverse DNS) and the SSL port check are skipped.

### RAG and Search
- **Local documents:** semantic search in a local SQLite vector index. Documents are added from Python; web results are not indexed.
- **Provider fallback:** the next search provider is tried when one returns nothing.
- **Caching:** answers are cached with an expiry time to avoid repeated work.

## Interfaces and Tooling

### Interactive CLI
Terminal interface with Markdown output, slash commands with Tab completion, context usage (`/status`), model switching (`/model`) and a settings menu (`/settings`). `/help` lists all commands.

### FastAPI REST API
- **Main endpoints:** `/query`, `/query-adaptive`, `/osint/query`, `/memory` and `/health`.
- **Security:** API keys, roles, CSRF protection, rate limits and a separate session per user.

See the [API Reference](API-Reference.md).

### Health Monitoring Dashboard
`uv run python scripts/health-dashboard.py --monitor` shows CPU, RAM, disk, component status and latency percentiles in the terminal. `--tests` opens a graphical test dashboard.

### Model Arena
`uv run python -m arena` runs regression suites without a network (`smoke`, `capabilities`) and live comparisons of answers, scored by an LLM judge.

## Getting Started

1. Install [Ollama](https://ollama.com) and [uv](https://docs.astral.sh/uv/).
2. Clone and set up:
   ```bash
   git clone https://github.com/arn-c0de/Crawllama.git
   cd Crawllama
   ./setup.sh  # or setup.bat on Windows
   ```
3. Run:
   ```bash
   ./run.sh    # or run.bat
   ```

Details: [Installation guide](https://github.com/arn-c0de/Crawllama/blob/main/docs/getting-started/INSTALLATION.md).

## Developer Resources

- [Plugin Development](Plugin-Development.md)
- [API Reference](API-Reference.md)
- [Architecture Overview](Architecture-Overview.md)
- [Full documentation](https://github.com/arn-c0de/Crawllama/blob/main/docs/README.md)

To edit this wiki offline, clone it with `git clone https://github.com/arn-c0de/Crawllama.wiki.git`.
