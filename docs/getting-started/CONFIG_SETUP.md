# Configuration Files

> **Status:** Current | **Version:** v1.4.12 | **Last Updated:** 2026-12-04 | **Last Reviewed:** 2026-12-04

---

**Navigation:**
[Home](../../README.md) | [Docs](../README.md) | [Installation](INSTALLATION.md) | [Quickstart](QUICKSTART.md)

---

## `config/config.json.example` vs `config.json`

- **`config/config.json.example`**
  - Template with default runtime settings
  - Tracked in Git
- **`config.json`**
  - Your personal runtime configuration (LLM provider/model, search, RAG, cache, plugins, OSINT, memory, Tor, security, hallucination detection, logging, paths, context limits, UI)
  - **Not tracked in Git** (`.gitignore` excludes it)
  - Can be edited directly, via `/settings` in the CLI, or via `PATCH /config` (admin role) on the REST API

## `.env.example` vs `.env`

- **`.env.example`**
  - Template listing optional environment variables (API keys for search/OSINT/cloud LLMs, Tor overrides, FastAPI security settings, Redis URL)
  - Tracked in Git
- **`.env`**
  - Stores your actual secrets and API keys (for example `CRAWLLAMA_API_KEY`, `OPENAI_API_KEY`, `ANTHROPIC_API_KEY`, `GROQ_API_KEY`, `HIBP_API_KEY`, `TOR_MODE`, etc.)
  - **Not tracked in Git** — keep API keys in `.env` (or manage them via `python main.py --setup-keys`), not in `config.json`

> The setup scripts (`setup.sh` / `setup.bat`) automatically create `config.json` from `config/config.json.example` and `.env` from `.env.example` (with a freshly generated `CRAWLLAMA_API_KEY` and `chmod 600` on Unix) during first installation.
