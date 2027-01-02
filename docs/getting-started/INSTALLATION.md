# CrawlLama - Installation & Start

> **Status:** Current | **Version:** v1.4.12 | **Last Updated:** 2027-01-01 | **Last Reviewed:** 2027-01-01

**Navigation:**
[Home](../../README.md) | [Docs](../README.md) | [First Steps](QUICKSTART.md) | [Config Setup](CONFIG_SETUP.md) | [Config Reference](../guides/CONFIG_REFERENCE.md)

---

This is the complete first-time installation guide. Once CrawlLama is running, continue with [First Steps](QUICKSTART.md).

## Contents

1. [Prerequisites](#1-prerequisites)
2. [Install Ollama](#2-install-ollama)
3. [Clone and run setup](#3-clone-and-run-setup)
4. [Make sure Ollama is running](#4-make-sure-ollama-is-running)
5. [Download a model](#5-download-a-model)
6. [Start CrawlLama](#6-start-crawllama)
7. [Verify the installation](#7-verify-the-installation)
8. [Ollama on another host, port, Docker or WSL](#8-ollama-on-another-host-port-docker-or-wsl)
9. [Choosing a model](#9-choosing-a-model)
10. [Web search and RAG](#10-web-search-and-rag)
11. [Troubleshooting](#11-troubleshooting)

---

## 1. Prerequisites

| Requirement | Notes |
|-------------|-------|
| **Git** | To clone the repository |
| **Ollama** | For local models ([ollama.com](https://ollama.com)). Alternatively an API key for OpenAI / Anthropic / Groq, see [CLOUD_LLM_INTEGRATION.md](../guides/CLOUD_LLM_INTEGRATION.md) |
| **Python 3.11.5+** | You do **not** need to install it yourself: `uv` provisions the pinned interpreter during setup |
| **Disk space** | ~1–2 GB for the project and `.venv`, plus the model (see [Choosing a model](#9-choosing-a-model)) |
| **RAM** | 8 GB minimum for 4B models, 16 GB recommended for the default `qwen3:8b`. A GPU is optional but makes answers much faster |
| **Internet** | Needed for setup, model downloads and web search. Offline use is possible afterwards with `--no-web` |

---

## 2. Install Ollama

Skip this step if `ollama --version` already works.

| Platform | Install |
|----------|---------|
| **Windows** | Download the installer from [ollama.com/download](https://ollama.com/download). Ollama then runs in the background (tray icon) |
| **macOS** | Download the app from [ollama.com/download](https://ollama.com/download). Ollama then runs in the background (menu bar icon) |
| **Linux** | `curl -fsSL https://ollama.com/install.sh \| sh`. This installs Ollama as a `systemd` service that starts automatically |

---

## 3. Clone and run setup

Install `uv` 0.9.8 or newer ([uv installation guide](https://docs.astral.sh/uv/getting-started/installation/)) and confirm that `uv --version` works in your terminal before running setup.

**Linux/macOS:**

```bash
git clone https://github.com/arn-c0de/Crawllama.git
cd Crawllama
chmod +x setup.sh run.sh
./setup.sh
```

**Windows:**

```cmd
git clone https://github.com/arn-c0de/Crawllama.git
cd Crawllama
setup.bat
```

> **Note:** The first dependency installation (handled by `uv` from `pyproject.toml` and `uv.lock`) can take **5–10 minutes** or longer, because some packages are large. Let it finish.

### What the setup script does

1. Checks for `uv`, which manages the pinned Python interpreter (`>=3.11.5`) and the virtual environment (`.venv`)
2. On Linux/macOS, checks and installs optional OS packages for the GUI dashboard (`tkinter` and a clipboard tool such as `xclip` or `wl-clipboard`)
3. Asks which optional features to install (see below) and runs `uv sync`
4. Creates the runtime directories under `data/`, plus `logs/` and `plugins/`
5. Creates `.env` with independent `CRAWLLAMA_API_KEY` and `RATE_LIMIT_SECRET` values and creates `config.json` from its template. On Unix both files are created with owner-only permissions. Existing files are kept.
6. Installs a `crawllama` launcher command into `~/.local/bin`
7. Checks whether Ollama is reachable at `http://127.0.0.1:11434`

### What to answer at the setup prompts

Everything needed for chat, web search and RAG is in the core install. The prompts only add optional extras, and you can add any of them later with `uv sync --extra <name>`.

| Prompt | Extra | Recommendation for a first install |
|--------|-------|------------------------------------|
| LLM Provider | `ollama` / `openai` / `anthropic` / `groq` | Enter `1` (Ollama). Ollama needs no extra packages; add a cloud provider only if you have an API key |
| Install FastAPI Server? | `api` | `n`, unless you want the REST API (`./run_api.sh`) |
| Install OSINT Features? | `osint` | `y` if you plan to use `phone:` / `domain:` lookups (adds `phonenumbers`, `dnspython`, social media clients) |
| Install optional LinkedIn API support? | `linkedin` | `n` (needs a LinkedIn account and Python 3.12+, review the LinkedIn ToS first) |
| Install Testing Tools? | `testing` | `n`, unless you develop on CrawlLama |

Adding an extra later:

```bash
uv sync --extra api --extra osint    # also: openai, anthropic, groq, linkedin, testing
uv sync --extra all                  # all common runtime features (excludes linkedin and testing)
```

> `uv sync` installs exactly the extras you name and removes the others, so list every extra you want in one command.

---

## 4. Make sure Ollama is running

On Windows, macOS and Linux (systemd install), Ollama usually **already runs as a background service**. Check first:

```bash
curl http://127.0.0.1:11434/api/tags
```

- **You get JSON** (e.g. `{"models":[...]}`): Ollama is running. Continue with step 5.
- **Connection refused**: start it in a separate terminal:

  ```bash
  ollama serve
  ```

> If `ollama serve` fails with `address already in use`, Ollama is already running. That is fine: continue with step 5.

On Windows without `curl`, open `http://127.0.0.1:11434` in a browser. It should show `Ollama is running`.

---

## 5. Download a model

```bash
ollama pull qwen3:8b
```

`qwen3:8b` is the default in `config.json`. To use a different model, see [Choosing a model](#9-choosing-a-model). The model name in `config.json` must match a model listed by `ollama list`.

---

## 6. Start CrawlLama

```bash
./run.sh            # Windows: run.bat
```

Or run `crawllama` from any directory once `~/.local/bin` is on your `PATH`.

**Always start CrawlLama through `run.sh` / `run.bat`, the `crawllama` launcher, or `uv run`**, so the managed virtual environment is used automatically.

```bash
./run.sh "What is Python?"              # Direct question
./run_api.sh                            # REST API server
```

All options are listed in [First Steps](QUICKSTART.md#direct-questions-and-options).

Manual alternative: `source .venv/bin/activate && python main.py` (Windows: `.venv\Scripts\activate` then `python main.py`).

---

## 7. Verify the installation

```bash
./run.sh --stats   # Windows: run.bat --stats
```

After the startup checks, CrawlLama prints statistics as JSON. Check that `model` shows the model you pulled and `web_enabled` is `true`. Then ask a first question:

```bash
./run.sh "What is the capital of France?"
```

If CrawlLama cannot reach Ollama, compare `llm.base_url` in `config.json` with the address from step 4.

---

## 8. Ollama on another host, port, Docker or WSL

CrawlLama talks to Ollama through `llm.base_url` in `config.json` (in the project root):

```json
"llm": {
  "provider": "ollama",
  "base_url": "http://127.0.0.1:11434",
  "model": "qwen3:8b"
}
```

Change `base_url` when Ollama does not run on the same machine at the default port:

| Setup | `base_url` |
|-------|------------|
| Same machine, default port | `http://127.0.0.1:11434` (default) |
| Same machine, other port | `http://127.0.0.1:<port>` |
| Another machine in your network | `http://<server-ip>:11434` |
| CrawlLama in Docker, Ollama on the host | `http://host.docker.internal:11434` (on Linux, start the container with `--add-host=host.docker.internal:host-gateway`) |
| CrawlLama in WSL2, Ollama on Windows | `http://<windows-host-ip>:11434` (the IP from `ip route show default` inside WSL), or enable WSL mirrored networking and keep `127.0.0.1` |

By default Ollama only listens on `127.0.0.1`. To reach it from another machine, container or WSL, start the **Ollama server** with `OLLAMA_HOST=0.0.0.0:11434` (see the [Ollama FAQ](https://github.com/ollama/ollama/blob/main/docs/faq.md)).

> **Security:** The Ollama API has no authentication. Only expose it on trusted networks or behind a firewall, never directly to the internet.

Test the address from the machine that runs CrawlLama:

```bash
curl http://<server-ip>:11434/api/tags
```

If CrawlLama cannot reach Ollama at startup, it offers the option `url`: enter the server address there, CrawlLama tests it and can save it to `config.json` for you.

You can also change the provider and model inside the CLI with `/settings`. All LLM options are listed in the [Config Reference](../guides/CONFIG_REFERENCE.md#1-llm--language-model-settings).

---

## 9. Choosing a model

Any Ollama chat model works. These are the tested ones:

| Model | Download size* | RAM / VRAM needed* | Notes |
|-------|---------------|--------------------|-------|
| `qwen3:4b` | ~2.5 GB | ~4–6 GB | Smaller and faster, for 8 GB machines |
| `qwen3:8b` | ~5 GB | ~8–10 GB | **Default, recommended** |
| `deepseek-r1:8b` | ~5 GB | ~8–10 GB | Strong reasoning, slower answers |
| `llama3.1:8b` | ~5 GB | ~8–10 GB | Strong general model |
| `mistral:7b` | ~4 GB | ~6–8 GB | Fast 7B model |
| `phi3:14b` | ~8 GB | ~12–16 GB | Higher quality, needs more memory |

\* Approximate values for Ollama's default 4-bit quantization. Larger context windows and other quantizations (Q8, FP16) need more. The model runs on the GPU if it fits into VRAM, otherwise (partly) on the CPU, which is much slower.

To switch models, run `ollama pull <name>`, then use `/model <name>` in the CLI, set `llm.model` in `config.json`, or override the model for a single run with `./run.sh --model <name> "..."`.

> **Set the context window for models CrawlLama does not know.** With `"context_window": 0`, it looks the size up in a built-in list and assumes only 4096 tokens for unknown Ollama models, so long questions and sources are cut off. Set for example `"context_window": 16384` in the `llm` section. The models in the table are known. Larger windows need more memory; on machines with 8 GB, a smaller window can help.

### Freeing RAM/VRAM

Ollama keeps the model loaded for `llm.keep_alive` after the last request (default `"10m"`), so the next question starts without a load delay. To free the memory right away, for example before gaming or another GPU job:

```bash
crawllama --stop        # or ./run.sh --stop / run.bat --stop
```

It unloads the model set in `config.json` (or the one given with `--model`). Ollama itself keeps running. `ollama ps` shows which models are currently loaded. To unload automatically, set `"keep_alive": 0` (unload after every answer, slower) or `"unload_on_exit": true` (unload when CrawlLama exits), see the [Config Reference](../guides/CONFIG_REFERENCE.md#1-llm--language-model-settings).

---

## 10. Web search and RAG

Web search and RAG **need no separate setup**. Both use the model from the `llm` section to write answers.

- **Web search** (`search` section): uses DuckDuckGo by default, no API key needed. Brave and Serper are optional fallbacks configured with `BRAVE_API_KEY` / `SERPER_API_KEY` in `.env`. Your own [SearXNG instance](../guides/SEARCH_LIMITATIONS.md#searxng) works as well. The default region is `de-de`; change it with `search.region` (e.g. `us-en`, or `wt-wt` for worldwide).
- **RAG** (`rag` section): enabled by default and stored in a local SQLite index in `data/embeddings/`. Embeddings are computed by the local embedding model (`all-MiniLM-L6-v2`, ONNX), **not** by Ollama, so you do not need to pull an embedding model. The `rag.embedding_model` setting is currently not used.

> **First RAG use:** The verified embedding model is downloaded on first use (about 80 MB) under `data/embeddings/.models/`. CrawlLama can also reuse verified files from the legacy MiniLM cache. See the [RAG guide](../guides/RAG_ANALYSIS.md) for migration and offline setup.

---

## 11. Troubleshooting

| Issue | Solution |
|-------|----------|
| `uv not found` / `.venv` missing | Install uv, open a new terminal, and run setup |
| `Ollama not running` / connection refused | Check with `curl http://127.0.0.1:11434/api/tags`. If nothing answers, start `ollama serve` (see [step 4](#4-make-sure-ollama-is-running)) |
| `ollama serve`: `address already in use` | Ollama already runs as a service. Nothing to do |
| `Model not found` | `ollama list` shows the installed models. Pull the one named in `config.json`: `ollama pull qwen3:8b` |
| Ollama runs on another host / in Docker / WSL | Set `llm.base_url`, see [step 8](#8-ollama-on-another-host-port-docker-or-wsl) |
| Answers are very slow | The model does not fit into GPU memory or runs on CPU. Try `qwen3:4b` |
| GPU memory still used after quitting | Ollama keeps the model for `keep_alive` (10 min). Free it now with `crawllama --stop` |
| Missing optional extra (e.g. FastAPI) | `uv sync --extra api` plus the extras you already use (or run setup again) |
| RAG index unavailable | Check that the embeddings directory is writable by CrawlLama. For migration problems, preserve the old database and see the [RAG guide](../guides/RAG_ANALYSIS.md). |
| Anything else | Run with `--debug` and check `logs/app.log` |

---

## Files After Installation

| Path | Content |
|------|---------|
| `config.json` / `.env` | Your settings / your secrets and API keys (both git-ignored) |
| `data/` | Cache, local SQLite vector store (`embeddings/`), sessions, memory store and exports |
| `logs/app.log` | Application log |
| `.venv/` | Virtual environment, managed by `uv` |

**Support:** [GitHub Issues](https://github.com/arn-c0de/Crawllama/issues) · [crawllama.support@protonmail.com](mailto:crawllama.support@protonmail.com)
