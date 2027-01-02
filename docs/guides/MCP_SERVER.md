# MCP Server Guide

> **Status:** Current | **Version:** v1.4.12 | **Last Updated:** 2027-01-02 | **Last Reviewed:** 2027-01-02

---

**Navigation:** [Home](../../README.md) | [Docs](../README.md) | [Config Reference](CONFIG_REFERENCE.md) | [Tor Mode](TOR_MODE.md)

---

`mcp_server.py` offers CrawlLama's tools to Claude Code and other clients of the [Model Context Protocol](https://modelcontextprotocol.io/). The client starts it and talks to it over stdin and stdout. CrawlLama's own language model is not used.

## Setup

```bash
uv sync --extra all        # contains the extra "mcp"
claude mcp add crawllama -- uv run --directory /path/to/Crawllama python mcp_server.py
```

Other clients need the same command in their configuration:

```json
{
  "mcpServers": {
    "crawllama": {
      "command": "uv",
      "args": ["run", "--directory", "/path/to/Crawllama", "python", "mcp_server.py"]
    }
  }
}
```

## Tools

| Tool | Input | Purpose |
|------|-------|---------|
| `web_search` | `query` | Search with the configured providers |
| `read_page` | `url` | Text of a web page or PDF, with contact details and links |
| `wiki_lookup` | `query` | German Wikipedia |
| `rag_search` | `query` | Search the local documents. Missing if `rag.enabled` is `false` |
| `osint_lookup` | `kind` (`email`, `phone`, `domain`, `ip`, `username`), `value` | Public information about one target. Missing if `osint.enabled` is `false` |

## Rules

- `config.json` and `.env` of the CrawlLama directory apply. Restart the client after a change.
- **Tor mode:** the server does not start if Tor is enabled but unreachable.
- **OSINT:** accept the terms once in the CLI or web UI. Lookups count against the same hourly limits.
- **Privacy:** the client receives all results. With a cloud model, hits from your local documents leave this computer; set `rag.enabled` to `false` to prevent that.
- Web content is marked as untrusted and filtered for prompt injection, as for CrawlLama's own agents.
- Logs go to stderr and the configured log file.
