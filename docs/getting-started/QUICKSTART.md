# CrawlLama - First Steps

> **Status:** Current | **Version:** v1.4.12 | **Last Updated:** 2026-12-06 | **Last Reviewed:** 2026-12-06

---

**Navigation:**
[Home](../../README.md) | [Docs](../README.md) | [Installation](INSTALLATION.md) | [LangGraph](../guides/LANGGRAPH_GUIDE.md) | [OSINT](../osint/OSINT_USAGE.md)

---

This guide starts where the installation ends. **Not installed yet?** Follow [INSTALLATION.md](INSTALLATION.md) first: it covers Ollama, setup, model download, remote Ollama servers and troubleshooting.

Short version for experienced users:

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

```
 What is Python?
 How does photosynthesis work?
 Compare Python and Rust for CLI tooling
```

CrawlLama decides on its own whether a question needs a web search or several reasoning steps (multi-hop). Simple questions are answered directly.

### Slash Commands

Built-in commands start with `/`:

| Command | Description |
|---------|-------------|
| `/help` | Show all commands |
| `/settings` | Change provider, model, search, RAG and more |
| `/stats` / `/status` | Agent statistics / system status |
| `/model [name]` | Show installed Ollama models, or switch to one (saves and restarts) |
| `/clear` | Clear the conversation |
| `/save`, `/load`, `/export` | Save, load or export the session |
| `/export-report md` | Export an (optionally encrypted) report |
| `/exit` | Quit |

Memory (`remember`, `recall`, `forget`) and OSINT operators are typed **without** a slash:

```
 remember my project uses PostgreSQL 16
 ip:8.8.8.8
 domain:example.com
 username:octocat
```

See [OSINT_USAGE.md](../osint/OSINT_USAGE.md) for all operators. `phone:` and `domain:` need the `osint` extra (`uv sync --extra osint`).

---

## Working with Search Results (Sources)

After a web search, the answer cites its sources with numbers (`[1]`, `[2]`, ...). You can then pick results by number. CrawlLama loads the full page of that result and answers from it, without running a new search:

| Input | What happens |
|-------|--------------|
| `source 2` | Load result 2 and summarize it |
| `summarize source 1` | Summarize result 1 |
| `source 3: find the contact information` | Search within the page of result 3 |
| `sources 1, 3 and 5` | Load several results together |
| `sources 1-3` | Range: results 1, 2 and 3 |
| `search source 2 and 4 for prices` | Look for a topic across several pages |
| `compare source 1 and 2` | Compare two results |
| `connection between source 1 and 3` | Analyze how two results are related |
| `https://example.com/page` | Load a page directly by URL |

- German works the same: `quelle 2`, `quellen 1, 3 und 5`, `ergebnis 1 und 2`, `fasse quelle 2 zusammen`.
- The numbers always refer to the **most recent search**. `/clear` deletes the stored results.
- Use `<` at the start for a follow-up that should only use the conversation so far, without a new web search: `< who founded it?`

Example:

```
 What are the best Python web frameworks in 2026?
 ... answer with sources [1] – [6] ...
 source 2
 ... summary of the page behind result 2 ...
 compare source 1 and 3
```

---

## Direct Questions

```bash
./run.sh "Who developed the theory of relativity?"
./run.sh --no-web "Explain photosynthesis"      # No web search, model knowledge only
./run.sh --model qwen3:4b "Quick summary of HTTP/3"
TOR_MODE=1 ./run.sh "Check latest privacy news" # Route traffic through Tor
```

| Windows | Linux/macOS | Description |
| ------- | ----------- | ----------- |
| `run.bat` | `./run.sh` | Interactive mode |
| `run.bat "Question"` | `./run.sh "Question"` | Direct question |
| `run.bat --stats` | `./run.sh --stats` | Show stats |
| `run.bat --clear-cache` | `./run.sh --clear-cache` | Clear cache |
| `run.bat --no-web` | `./run.sh --no-web` | Offline mode |
| `run.bat --model <name>` | `./run.sh --model <name>` | Override model |
| `run.bat --debug` | `./run.sh --debug` | Debug mode |
| `run.bat --setup-keys` | `./run.sh --setup-keys` | Interactive API key setup |
| `run.bat --stop` | `./run.sh --stop` | Unload the Ollama model from RAM/VRAM now |

---

## Customize Configuration

Your settings live in `config.json` in the project root (created by setup from `config/config.json.example`). The easiest way to change them is `/settings` in the CLI. To edit the file directly, change only the keys you need, for example:

```json
{
  "llm": {
    "base_url": "http://127.0.0.1:11434",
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

---

## Example Session

```
$ ./run.sh

 What is the capital of Germany?
The capital of Germany is **Berlin**.

 How many inhabitants does Berlin have?
Berlin has about **3.7 million** inhabitants.

 /exit
Goodbye!
```

---

## Further Documentation

* [INSTALLATION.md](INSTALLATION.md) – Installation and troubleshooting
* [ADAPTIVE_HOPS_QUICKSTART.md](ADAPTIVE_HOPS_QUICKSTART.md) – How questions are routed
* [LANGGRAPH_GUIDE.md](../guides/LANGGRAPH_GUIDE.md) – Multi-hop reasoning
* [TOR_MODE.md](../guides/TOR_MODE.md) – Anonymous mode

Problems? [GitHub Issues](https://github.com/arn-c0de/Crawllama/issues)
