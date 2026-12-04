# CrawlLama - Installation & Start

> **Status:** Current | **Version:** v1.4.12 | **Last Updated:** 2026-12-04 | **Last Reviewed:** 2026-12-04

---

**Navigation:**
[Home](../../README.md) | [Docs](../README.md) | [Quickstart](QUICKSTART.md) | [LangGraph](../guides/LANGGRAPH_GUIDE.md)

---

## Prerequisites

- **Python 3.11.5+** (automatically provisioned by `uv` during setup)
- **Git** to clone the repository
- **Ollama** (recommended for local models) or an API key for OpenAI / Anthropic / Groq

## Quick Installation

### Windows

1. **Run setup:**
```cmd
setup.bat
```

2. **Start Ollama (separate terminal):**

```cmd
ollama serve
```

> **Note:** The first dependency installation (handled by `uv` from `pyproject.toml` and `uv.lock`) may take **5–10 minutes** or longer for packages such as `torch` and `sentence-transformers`. Wait until installation completes.

3. **Download Model:**

```cmd
ollama pull qwen3:8b
```

4. **Start CrawlLama:**

```cmd
run.bat
```
(Or run `crawllama` from any directory once `~/.local/bin` is on your `PATH`.)

---

### Linux/macOS

1. **Run setup:**

```bash
chmod +x setup.sh run.sh
./setup.sh
```

2. **Start Ollama (separate terminal):**

```bash
ollama serve
```

3. **Download Model:**

```bash
ollama pull qwen3:8b
```

4. **Start CrawlLama:**

```bash
./run.sh
```

---

## What setup.bat / setup.sh Does

1. Checks for (or installs) `uv`, which manages the pinned Python interpreter (`>=3.11.5`) and virtual environment (`.venv`)
2. On Linux/macOS, checks and installs optional OS packages for the GUI dashboard (`tkinter` and a clipboard tool such as `xclip` or `wl-clipboard`)
3. Prompts you to select optional feature extras (`ollama`, `openai`, `anthropic`, `groq`, `api`, `osint`, `linkedin`, `testing`) and runs `uv sync`
4. Creates runtime directories (`data/cache/`, `data/embeddings/`, `data/history/`, `logs/`, `plugins/`)
5. Copies `.env.example` → `.env` (generating a secure `CRAWLLAMA_API_KEY` and setting `chmod 600` on Unix) and `config/config.json.example` → `config.json`
6. Installs a `crawllama` launcher command into `~/.local/bin`
7. Checks whether Ollama is running

To add an optional feature later:
```bash
uv sync --extra api       # FastAPI server
uv sync --extra osint     # OSINT tools (phonenumbers, dnspython, ...)
uv sync --extra openai    # Cloud LLM provider (openai / anthropic / groq)
uv sync --extra testing   # pytest and testing plugins
uv sync --extra all       # All common runtime features (excludes linkedin)
```

---

## Using run.bat / run.sh (or `uv run`)

**Use the run scripts, the `crawllama` launcher, or `uv run`** so the managed virtual environment is always used automatically.

**Examples:**

```bash
# Interactive mode
./run.sh                    # or run.bat / crawllama

# Direct question
./run.sh "What is Python?"

# Options
./run.sh --no-web "Offline question"
./run.sh --model qwen3:4b "Quick question"
./run.sh --debug "Debug mode"
./run.sh --stats
./run.sh --clear-cache
./run.sh --setup-keys
```

To start the REST API server:
```bash
./run_api.sh                # Windows: run_api.bat
```

---

## Manual venv Activation

**Windows:**

```cmd
.venv\Scripts\activate
python main.py
```

**Linux/macOS:**

```bash
source .venv/bin/activate
python main.py
```

---

## Directory Structure After Installation

```
crawllama/
├── .venv/ # Virtual environment
├── data/
│ ├── cache/ # Web cache
│ ├── embeddings/ # ChromaDB
│ └── history/ # Chat history
├── logs/
│ └── app.log # Logs
├── setup.bat/setup.sh # Setup scripts
├── run.bat/run.sh # Start scripts
└── ...
```

---

## Common Issues

| Issue | Solution |
| -------------------- | ------------------------------------------------- |
| `uv not found` / `.venv` missing | Run `setup.bat` or `./setup.sh` again |
| `Ollama not running` | Start Ollama: `ollama serve` in separate terminal |
| `Model not found` | Download: `ollama pull qwen3:8b` |
| Missing optional extra (e.g. FastAPI) | Run `uv sync --extra api` (or re-run setup) |

---

## Alternative Models

```bash
# Default (recommended)
ollama pull qwen3:8b

# Strong reasoning
ollama pull deepseek-r1:8b

# Faster, smaller
ollama pull qwen3:4b

# Larger, more accurate
ollama pull llama3.1:8b
ollama pull mistral:7b

# Very high performance, more RAM
ollama pull phi3:14b
```

> **Disk Space Note:** After setup + models, expect 1–2 GB minimum; larger models may require 6–20+ GB depending on quantization format.

---

## Test Installation

```bash
# Show system stats
./run.sh --stats   # Windows: run.bat --stats
```

Expected output:

```json
{
  "tools_available": 3,
  "web_enabled": true,
  "model": "qwen3:8b",
  "cache": {...},
  "rag": {...}
}
```

---

## Support

* **GitHub Issues:** [Crawllama Issues](https://github.com/arn-c0de/Crawllama/issues)
* **Email:** [crawllama.support@protonmail.com](mailto:crawllama.support@protonmail.com)
* **Documentation:** `README.md`, `QUICKSTART.md`
* **Debug Mode:** `run.bat --debug` or `./run.sh --debug`

