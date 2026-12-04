# Tor Mode Guide

> **Status:** Current | **Version:** v1.4.12 | **Last Updated:** 2026-12-04 | **Last Reviewed:** 2026-12-04

---

**Navigation:** [Home](../../README.md) | [Docs](../README.md) | [Config Reference](CONFIG_REFERENCE.md) | [Security](../../SECURITY.md)

---

## Overview

CrawlLama includes an optional global **Tor mode** (`utils/tor_mode.py`) that routes **all** outbound web traffic — web search (DuckDuckGo/Brave/Serper), crawler/page reader, `robots.txt` checks, Wikipedia lookups, OSINT & breach lookups, and cloud LLM SDK calls — through a Tor SOCKS5 proxy (`socks5h://127.0.0.1:9050` by default).

Key guarantees:
- **Fail-closed startup:** When Tor mode is enabled, CrawlLama verifies connectivity via `https://check.torproject.org/api/ip` during startup (`cli/bootstrap.py` / `api/startup.py`). If Tor is unreachable or traffic does not exit via a Tor node, startup aborts immediately with no silent direct fallback.
- **No local DNS leaks:** All SOCKS URLs use `socks5h://` (remote DNS resolution at the Tor exit) and `aiohttp-socks` uses `rdns=True`. Local DNS lookups (SSRF pre-resolution, MX checks, reverse DNS via `core/osint/_common.py`) are skipped while Tor mode is active.
- **Local/LAN traffic stays direct:** Loopback and RFC 1918 / link-local addresses (`localhost`, `127.0.0.1`, `::1`, `10.0.0.0/8`, `172.16.0.0/12`, `192.168.0.0/16`, `169.254.0.0/16`) stay on `NO_PROXY`, so a local Ollama server remains reachable without leaving your machine.
- **Zero impact when disabled:** With Tor mode off (default), normal networking behavior is unchanged.

---

## Prerequisites

1. **Install and start a local Tor service:**
   ```bash
   # Debian / Ubuntu
   sudo apt install tor
   sudo systemctl enable --now tor

   # macOS (Homebrew)
   brew install tor
   brew services start tor
   ```
   By default, Tor listens on `127.0.0.1:9050` (Tor Browser uses port `9150`).

2. **Python dependencies:**
   - `pysocks` and `aiohttp-socks` are already installed as core dependencies via `uv sync`.
   - For cloud LLM providers over Tor, install the provider extra (each includes `httpx[socks]`):
     ```bash
     uv sync --extra openai       # or anthropic / groq
     ```

---

## Configuration

Tor mode can be enabled via **environment variables** (highest priority) or via **`config.json`**.

### Option A: Environment Variables (`.env` or shell)

Environment variables override the `"tor"` block in `config.json`:

```bash
TOR_MODE=1                 # truthy values: 1, true, yes, on
TOR_SOCKS_HOST=127.0.0.1   # optional (default: 127.0.0.1)
TOR_SOCKS_PORT=9050        # optional (default: 9050; use 9150 for Tor Browser)
```

One-off CLI run through Tor:
```bash
TOR_MODE=1 ./run.sh "Check latest privacy news"
```

### Option B: `config.json`

```json
{
  "tor": {
    "enabled": true,
    "socks_host": "127.0.0.1",
    "socks_port": 9050
  }
}
```

---

## How Enforcement Works (Layered Defense)

1. **Process Environment (`utils/tor_mode.activate`):**
   Exports `HTTP_PROXY`, `HTTPS_PROXY`, `ALL_PROXY` (upper and lower case) and `DDGS_PROXY` pointing to `socks5h://<host>:<port>`, and preserves/augments `NO_PROXY` with loopback and private ranges. Calling `deactivate()` restores the exact pre-activation environment (even if `activate()` was called more than once).
2. **Explicit Client Wiring:**
   - `utils/safe_fetch.py` (`SafeFetcher`) passes `requests_proxies()` explicitly and skips local DNS pre-resolution.
   - `aiohttp` OSINT modules use `aiohttp_connector()` (`ProxyConnector.from_url(..., rdns=True)`).
   - DuckDuckGo (`ddgs`) receives `ddgs_proxy()`.
   - Cloud LLM clients (`core/cloud_llm_client.py`) pass `sdk_http_client()` (`httpx.Client(proxy=...)`).
3. **DNS Leak Prevention:**
   - `core/osint/_common.py` (`reverse_dns`) returns `None` when `is_tor_enabled()` is `True`.
   - `core/osint/email_intel.py` skips local MX DNS checks and does **not** treat a skipped check as proof that the domain exists.

---

## Programmatic API (`utils/tor_mode.py`)

```python
from utils.tor_mode import (
    TorConfig,
    activate,
    deactivate,
    initialize_tor_mode,
    is_tor_enabled,
    verify_tor_connectivity,
)

# Startup helper (loads config + env, activates, verifies via check.torproject.org)
tor_cfg = initialize_tor_mode(app_config)
if tor_cfg.enabled:
    print("Tor active via", tor_cfg.proxy_url)
```

Exceptions:
- `TorConfigurationError` — invalid SOCKS port or missing SOCKS dependency (`aiohttp-socks`, `httpx[socks]`).
- `TorUnavailableError` — Tor proxy unreachable or `check.torproject.org` reports `IsTor: false`.

---

## Troubleshooting

| Symptom | Cause | Fix |
|---------|-------|-----|
| `TorUnavailableError: Tor network is unreachable` | Tor daemon not running or wrong port | Start `tor` (`systemctl status tor`) or set `TOR_SOCKS_PORT=9150` for Tor Browser |
| `Traffic through the configured SOCKS proxy does NOT exit via Tor` | Proxy points to a non-Tor SOCKS server | Point `TOR_SOCKS_HOST`/`TOR_SOCKS_PORT` to a real Tor SOCKS listener |
| `Tor mode with cloud LLM providers requires 'httpx[socks]'` | Provider extra not synced | Run `uv sync --extra openai` (or `anthropic` / `groq`) |
| Slow initial startup (up to 30s) | Tor circuit build + `check.torproject.org` check (`TOR_CHECK_TIMEOUT = 30`) | Wait for Tor bootstrap to reach 100% before starting CrawlLama |

---

## Testing

```bash
uv run pytest tests/unit/test_tor_mode.py -v
```
