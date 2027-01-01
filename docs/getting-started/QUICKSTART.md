# CrawlLama - First Steps

> **Status:** Current | **Version:** v1.4.12 | **Last Updated:** 2027-01-01 | **Last Reviewed:** 2027-01-01

**Navigation:**
[Home](../../README.md) | [Docs](../README.md) | [Installation](INSTALLATION.md) | [LangGraph](../guides/LANGGRAPH_GUIDE.md) | [OSINT](../osint/OSINT_USAGE.md)

---

This guide starts where the installation ends. **Not installed yet?** Follow [INSTALLATION.md](INSTALLATION.md) first. Short version, with `uv` and Ollama already installed:

```bash
git clone https://github.com/arn-c0de/Crawllama.git && cd Crawllama
./setup.sh                                  # Windows: setup.bat
curl http://127.0.0.1:11434/api/tags        # Ollama running? If not: ollama serve
ollama pull qwen3:8b
./run.sh                                    # Windows: run.bat
```

---

## Interactive Mode

Start CrawlLama without a question and type your questions at the prompt:

```bash
./run.sh            # Windows: run.bat  (or `crawllama` from any directory)
```

On the first start, CrawlLama asks whether you accept the OSINT Terms of Use. If you decline, normal search still works.

CrawlLama decides on its own whether a question needs a web search or several reasoning steps (multi-hop). Simple questions are answered directly.

### Slash Commands

Built-in commands start with `/`. Tab completes their names, and a mistyped command such as `/hlep` gets a suggestion.

| Command | Description |
|---------|-------------|
| `/` or `/help` | List all commands; `/help <command>` explains one |
| `/settings` | Change provider, model, search, RAG and more |
| `/model [name]` | Show installed Ollama models, or switch to one (saves and restarts) |
| `/stats` / `/status` | Agent statistics / context usage |
| `/save`, `/load` | Save or reload the session |
| `/clear` | Reset the session (history and cache) |
| `/clear-cache`, `/clear-memory`, `/clear-all` | Clear the cache, the memory store, or everything |
| `/export` | Export the memory store to `data/exports/` (JSON and TXT) |
| `/export-report md` or `txt` | Save the last answer as an [encrypted report](../guides/EXPORT_REPORT.md) |
| `/plugins` | Show loaded plugins and their commands |
| `/restart` | Restart the agent and reload the configuration |
| `/exit` or `/quit` | Quit |

### Memory and OSINT

Memory requests and OSINT operators are typed **without** a slash:

| Input | What happens |
|-------|--------------|
| `remember the email admin@example.com` | Stores the email address. Phone numbers work the same way |
| `remember note:check the imprint` | Stores a value directly (also `email:`, `phone:`, `ip:`, `username:`, `domain:`) |
| `recall`, `recall emails`, `recall search:example` | Shows all entries, one category or matching entries |
| `forget email:admin@example.com` | Deletes one entry (also `phone:`, `ip:`, `username:`) |
| `forget category:emails`, `forget all:true` | Deletes a category or everything |
| `ip:8.8.8.8`, `domain:example.com`, `username:octocat` | OSINT lookup |

`phone:` and `domain:` need the `osint` extra (`uv sync --extra osint`). All operators: [OSINT_USAGE.md](../osint/OSINT_USAGE.md).

---

## Working with Search Results (Sources)

After a web search, the answer cites its sources with numbers (`[1]`, `[2]`, ...). You can then pick results by number. CrawlLama loads the full page of that result and answers from it, without running a new search:

| Input | What happens |
|-------|--------------|
| `source 2` | Load result 2 and summarize it |
| `source 3: find the contact information` | Search within the page of result 3 |
| `sources 1, 3 and 5` or `sources 1-3` | Load several results together |
| `search source 2 and 4 for prices` | Look for a topic across several pages |
| `compare source 1 and 2` | Compare two results |
| `connection between source 1 and 3` | Analyze how two results are related |
| `https://example.com/page` | Load a page directly by URL |

- German works the same: `quelle 2`, `quellen 1, 3 und 5`, `ergebnis 1 und 2`, `fasse quelle 2 zusammen`.
- The numbers always refer to the **most recent search**. `/clear` deletes the stored results.
- Start a follow-up with `<` to use only the conversation so far, without a new web search: `< who founded it?`

---

## Direct Questions and Options

On Windows, use `run.bat` instead of `./run.sh`.

| Command | Description |
| ------- | ----------- |
| `./run.sh "Question"` | Answer one question and exit |
| `./run.sh --no-web "Question"` | No web search and no multi-hop; model knowledge only |
| `./run.sh --model <name> "Question"` | Override the model for this run |
| `TOR_MODE=1 ./run.sh "Question"` | Route web traffic through [Tor](../guides/TOR_MODE.md) |
| `./run.sh --debug` | Debug logging |
| `./run.sh --stats` | Show agent statistics |
| `./run.sh --clear-cache` | Clear the cache |
| `./run.sh --stop` | Unload the Ollama model from RAM/VRAM now |
| `./run.sh --setup-keys` | Enter Serper, Brave and OpenAI API keys |

---

## Customize Configuration

Your settings live in `config.json` in the project root. The easiest way to change them is `/settings` in the CLI. To edit the file directly, change only the keys you need, for example:

```json
{
  "llm": {
    "model": "deepseek-r1:8b",
    "temperature": 0.7
  },
  "search": {
    "region": "us-en"
  }
}
```

- Ollama on another host, in Docker or WSL: [INSTALLATION.md § 8](INSTALLATION.md#8-ollama-on-another-host-port-docker-or-wsl)
- Which model to choose: [INSTALLATION.md § 9](INSTALLATION.md#9-choosing-a-model)
- Every option: [CONFIG_REFERENCE.md](../guides/CONFIG_REFERENCE.md)
- `config.json` vs `.env` (API keys): [CONFIG_SETUP.md](CONFIG_SETUP.md)
- Cloud LLMs (OpenAI, Anthropic, Groq): [CLOUD_LLM_INTEGRATION.md](../guides/CLOUD_LLM_INTEGRATION.md)
- How questions are routed: [ADAPTIVE_HOPS_QUICKSTART.md](ADAPTIVE_HOPS_QUICKSTART.md)

Problems? See [Troubleshooting](INSTALLATION.md#11-troubleshooting) or open a [GitHub issue](https://github.com/arn-c0de/Crawllama/issues).
