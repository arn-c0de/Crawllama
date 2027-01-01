# Adaptive Hops – Quick Start Guide

> **Status:** Current | **Version:** v1.4.12 | **Last Updated:** 2027-01-01 | **Last Reviewed:** 2027-01-01

**Navigation:**
[Home](../../README.md) | [Docs](../README.md) | [Adaptive Hops Guide](../guides/ADAPTIVE_HOPS.md) | [API Usage](../guides/API_USAGE.md)

---

Adaptive Hops chooses the agent for every query automatically:

| Complexity | Agent | Example |
|------------|-------|---------|
| **LOW** | `SearchAgent` without tools | "What is Python?" |
| **MID** | `SearchAgent` with web tools | "Latest AI news" |
| **HIGH** | `MultiHopReasoningAgent`, up to 5 hops | "Compare X and Y, analyze trends, recommend the best option" |

- Queries that ask for a search or current information run at least as MID.
- An answer with a confidence below 0.5 is retried once, one level higher.
- Under high load (CPU above 80 % or memory above 85 %), HIGH queries run as MID.

---

## CLI

There is nothing to enable. Start CrawlLama and ask:

```bash
./run.sh          # Windows: run.bat
```

OSINT queries, numbered result references and `--no-web` sessions go directly to the `SearchAgent`. Set `ui.show_adaptive_report` in `config.json` to show or hide the Adaptive Intelligence Report after each answer.

## REST API

```bash
./run_api.sh      # Windows: run_api.bat
```

```bash
curl -X POST "http://localhost:8000/query-adaptive" \
  -H "X-API-Key: $CRAWLLAMA_API_KEY" \
  -H "Content-Type: application/json" \
  -d '{"query": "Compare AI in healthcare vs manufacturing"}'
```

Optional request fields: `force_complexity` (`"low"`, `"mid"`, `"high"`), `enable_escalation` (default `true`) and `use_tools` (default `true`). The response contains `answer`, `confidence`, `strategy` and `metadata`. Multi-hop answers also fill `steps`, `search_queries` and `reasoning_path`.

## Next Steps

- [Adaptive Hops Guide](../guides/ADAPTIVE_HOPS.md): detection rules, response format, custom thresholds in Python, tests and troubleshooting
- [API Usage](../guides/API_USAGE.md): all endpoints
