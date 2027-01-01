# Architecture Overview

> **Status:** Current | **Version:** v1.4.12 | **Last Updated:** 2027-01-01 | **Last Reviewed:** 2027-01-01

## Directory Structure

| Directory | Content |
|-----------|---------|
| `api/` | FastAPI REST server: routers, middleware, authentication, per-user sessions, startup checks |
| `cli/` | Interactive commands, startup, provider setup and settings editor |
| `core/` | `agent/` (standard agent), `adaptive_hops.py`, `langgraph_agent.py`, LLM clients, `plugins/`, `hallu/` (hallucination detection), `memory/` (OSINT store), `osint/` (with breach `sources/`), `health/` (monitoring and test dashboard), and the managers for CSRF, roles, audit log and API keys |
| `tools/` | Web search and ranking, Wikipedia, page reader, local vector search, OSINT tool |
| `utils/` | Logging, validation, SSRF-safe HTTP (`safe_fetch.py`), Tor mode, rate limiting, private file handling |
| `arena/` | Model Arena: regression suites and answer comparison (`python -m arena`) |
| `plugins/` | Your plugins (only run when listed in `config.json` with a matching SHA-256) |
| `data/` | Cache, embeddings, sessions, memory store, encrypted report exports |
| `tests/` | Unit, integration, OSINT, quality, arena and security tests |

## Components

### Language Models
- **Local (default):** Ollama through `core/llm_client.py`, default model `qwen3:8b`.
- **Cloud (optional):** OpenAI, Anthropic and Groq through `core/cloud_llm_client.py`.

### Agents
- **Adaptive System:** rates the query and selects the agent and the number of steps.
- **Search agent:** chooses one tool per question, or answers directly.
- **Multi-hop agent:** LangGraph workflow with follow-up searches and self-critique.
- **Context manager:** counts tokens with `tiktoken` (or an estimate) and fits prompts into the model's context window.

### Local Documents (RAG)
SQLite with the local `all-MiniLM-L6-v2` embedding model. Documents are added from Python; web results are not indexed.

### OSINT
Email, phone, IP, domain, social media and company modules in `core/osint/`, exchangeable breach sources (for example HIBP, LeakCheck, IntelX), and compliance checks with hourly limits.

### Storage

| Data | Storage |
|------|---------|
| CLI session | `data/session.json` |
| API sessions | One file per user in `data/sessions/` |
| Memory store | `data/memory.json`, and one file per API user in `data/sessions/memory/`; atomic writes |
| Cache | JSON files with expiry time and a size limit (least recently used entries are removed first) |
| Shared API state (optional) | Redis for rate limits, roles, CSRF tokens and API keys; local storage if Redis is not available at startup |

## Execution Flow

1. **Input** from the CLI or the REST API. Prompt-injection attempts and requests for private contact data are refused.
2. **Routing:** the Adaptive System rates the complexity; operators such as `email:` go to the OSINT modules.
3. **Execution:** simple questions use the search agent, complex ones the multi-hop agent.
4. **Tools** collect web pages, Wikipedia articles, local documents or plugin output. External text is filtered for prompt injection.
5. **Answer** in Markdown with sources. If confidence is low, the Adaptive System can escalate to a stronger agent.

## Security Model

- **Data flow:** with Ollama, questions are processed locally. Web searches and OSINT lookups contact external services, and a cloud provider receives the question and its context.
- **SSRF protection:** page requests to private or internal addresses are blocked.
- **Plugins:** allowlist and SHA-256 check before any plugin code runs.
- **API:** API keys, role-based access control, CSRF tokens, origin checks, rate limits and an audit log.
- **Tor mode (optional):** routes all outbound web traffic through Tor. Startup stops if Tor cannot be verified; hostnames are resolved remotely.

---
[Back to Home](Home.md)
