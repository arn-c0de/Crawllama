# Tor Mode Guide

> **Status:** Current | **Version:** v1.4.12 | **Last Updated:** 2027-01-01 | **Last Reviewed:** 2027-01-01

---

**Navigation:** [Home](../../README.md) | [Docs](../README.md) | [Config Reference](CONFIG_REFERENCE.md) | [Security](../../SECURITY.md)

---

## Overview

Tor mode (off by default, `utils/tor_mode.py`) routes **all** outbound web traffic through a Tor SOCKS5 proxy: web search, page reader, `robots.txt` checks, Wikipedia, OSINT and breach lookups, and cloud LLM calls.

- **Fail-closed startup:** the CLI and API verify the connection through `https://check.torproject.org/api/ip`. If Tor is unreachable or the traffic does not leave through a Tor exit, startup aborts. There is no fallback to a direct connection, neither at startup nor for later requests.
- **No local DNS leaks:** hostnames are resolved at the Tor exit (`socks5h://`, `rdns=True`). Lookups that cannot use the proxy are skipped: SSRF pre-resolution, MX checks, DNS analysis of domains, reverse DNS and the port 443 check.
- **Local traffic stays direct:** `localhost`, `127.0.0.1`, `::1`, `10.0.0.0/8`, `172.16.0.0/12`, `192.168.0.0/16` and `169.254.0.0/16` bypass the proxy, so a local Ollama server remains reachable.

**Effect on results:** domain and email reports contain less data, because their DNS sections are skipped. An email domain whose MX check was skipped is not reported as existing.

---

## Prerequisites

1. Install and start Tor. It listens on `127.0.0.1:9050`; Tor Browser uses port `9150`.
   ```bash
   # Debian / Ubuntu
   sudo apt install tor
   sudo systemctl enable --now tor

   # macOS (Homebrew)
   brew install tor
   brew services start tor
   ```
2. `uv sync` already installs the SOCKS packages `pysocks` and `aiohttp-socks`. Cloud LLM providers also need their extra, which includes `httpx[socks]`:
   ```bash
   uv sync --extra openai       # or anthropic / groq
   ```

---

## Configuration

| Environment variable | `config.json` | Default |
|----------------------|---------------|---------|
| `TOR_MODE` (`1`, `true`, `yes`, `on`; any other value = off) | `tor.enabled` | `false` |
| `TOR_SOCKS_HOST` | `tor.socks_host` | `127.0.0.1` |
| `TOR_SOCKS_PORT` | `tor.socks_port` | `9050` |

Environment variables (shell or `.env`) take precedence; `TOR_MODE=0` switches off a mode enabled in `config.json`.

```bash
TOR_MODE=1 ./run.sh "Check latest privacy news"
```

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

## How Enforcement Works

1. **Environment:** `activate()` sets `HTTP_PROXY`, `HTTPS_PROXY`, `ALL_PROXY` (upper and lower case) and `DDGS_PROXY`, and adds the local ranges to `NO_PROXY`. This covers every `requests` call, including third-party libraries. `deactivate()` restores the previous environment.
2. **Explicit wiring** where environment variables are not enough: `SafeFetcher` (`requests_proxies()`), `aiohttp` sessions (`aiohttp_connector()`), DuckDuckGo (`ddgs_proxy()`) and cloud LLM clients (`sdk_http_client()`). A proxy configured elsewhere is overridden.
3. **DNS guard:** code that would use the local resolver or a raw socket checks `is_tor_enabled()`. The OSINT modules share `tor_blocks_local_lookup()` in `core/osint/_common.py`.

## Programmatic API

```python
from utils.tor_mode import initialize_tor_mode

tor_config = initialize_tor_mode(app_config)  # loads config and environment, activates, verifies
if tor_config.enabled:
    print("Tor active via", tor_config.proxy_url)
```

Further functions: `load_tor_config`, `activate`, `deactivate`, `is_tor_enabled`, `get_tor_config`, `verify_tor_connectivity` (returns the exit IP address).

- `TorConfigurationError`: invalid SOCKS port or missing SOCKS package.
- `TorUnavailableError`: proxy unreachable, or the traffic does not leave through Tor.

---

## Troubleshooting

| Symptom | Cause | Fix |
|---------|-------|-----|
| `Tor mode is enabled but the Tor network is unreachable` | Tor is not running or uses another port | Start Tor (`systemctl status tor`) or set `TOR_SOCKS_PORT=9150` for Tor Browser |
| `Traffic through the configured SOCKS proxy does NOT exit via Tor` | The proxy is not a Tor SOCKS listener | Correct `TOR_SOCKS_HOST` / `TOR_SOCKS_PORT` |
| `Tor mode with cloud LLM providers requires 'httpx[socks]'` | Provider extra missing | `uv sync --extra openai` (or `anthropic` / `groq`) |
| Slow startup (up to 30 s) | Tor is still building a circuit | Wait until Tor has reached 100 % before starting CrawlLama |

Tests: `uv run pytest tests/unit/test_tor_mode.py -v`
