# Security Audit — CrawlLama

> **Status:** Historical (Partially Resolved) | **Version:** v1.4.11 (reviewed on v1.4.12) | **Last Updated:** 2027-01-01 | **Last Reviewed:** 2027-01-01

**Original date:** 2026-07-23, branch 1.4.11
**Method:** Multi-agent static review across 5 domains (API/web layer, AI-agent core, OSINT sources and crawling, crypto/secrets/config, dependencies/CI/infrastructure). Top findings were manually verified against the source.

## Summary

**No CRITICAL or HIGH exploitable issues were found.** The audit described the codebase as notably well hardened: no `eval`/`exec`/`subprocess`/`os.system`/`pickle` on untrusted input, no `verify=False`, no committed secrets, no `pull_request_target` misuse. The findings are MEDIUM and lower.

The status column was checked against the 1.4.12 working tree on 2027-01-01. Former `app.py` code now lives under `api/`.

| # | Severity | Area | Issue | Status |
|---|----------|------|-------|--------|
| 1 | MEDIUM | API | DEV_MODE loopback guard bypassable via uvicorn CLI `--host` | **Fixed** 2026-07-23 |
| 2 | MEDIUM | Secrets | `data/api_keys.json` written world-readable (no `0o600`) | **Fixed** 2026-07-23 |
| 3 | MEDIUM | Secrets | Audit log loses `0o600` after rotation | **Fixed** 2026-07-23 |
| 4 | MEDIUM | Agent | Indirect prompt injection: crawled content reaches the final-answer LLM (English-only blacklist) | **Mitigated** 2027-01-01, residual risk remains |
| 5 | MEDIUM/LOW | Agent | Crawled body text not HTML-escaped (XSS if a response is rendered as HTML) | **Accepted:** responses are plain text, frontends must escape them |
| 6 | LOW–MEDIUM | OSINT | Query/URL injection in `github_source.py` (raw email in URL) | **Fixed** 2026-07-23 |
| 7 | LOW | API | CORS `allow_credentials=True` with no guard against `ALLOWED_ORIGINS="*"` | **Fixed** 2026-07-23 |
| 8 | LOW | API | Auth failures not rate-limited (invalid-key brute force / resource use) | **Fixed** 2026-07-23 |
| 9 | LOW | Secrets | `APIKeyManager` ephemeral-secret fallback with no fail-closed guard | **Fixed** 2026-07-23 (persisted secret) |
| 10 | LOW | Secrets | `secret_scanner.py` writes matched secrets to disk in plain text | **Fixed** 2026-09-04 (commit `c2c1dc03`) |
| 11 | LOW | OSINT | aiohttp scraping paths lack redirect re-validation and size limits | **Fixed**, confirmed 2027-01-01 |
| 12 | LOW | OSINT | Direct `requests` breach sources bypass the central size guard | **Fixed**, confirmed 2027-01-01 |
| 13 | LOW | Infra | `curl \| sh` bootstrap of `uv` in `setup.sh` | **Fixed**, confirmed 2027-01-01 |
| 14 | LOW | CI | Bandit/Jekyll workflows pinned to stale branches, so SAST does not run | **Fixed:** Bandit since 1.4.12, Jekyll 2027-01-01 |
| 15 | INFO | Deps | ChromaDB server advisories | **Resolved** (dependency removed) |

---

## MEDIUM Findings

### 1. DEV_MODE loopback guard bypassable via uvicorn CLI `--host`

**Finding:** the startup guard in `app.py` read the bind host only from environment variables. With `CRAWLLAMA_DEV_MODE=true uvicorn app:app --host 0.0.0.0` it saw the default `127.0.0.1` and passed, while uvicorn listened externally.

**Impact:** DEV_MODE disables API key, CSRF and RBAC checks on every endpoint, including `/admin/*`, `/config` and `/dev/api-key`. This exposed an unauthenticated admin interface on the network.

**Fix:** `_dev_bypass_allowed(request)` (now in `api/security_config.py`) checks every request and grants the DEV_MODE relaxations only to loopback clients. It has since also been restricted to loopback host names, unproxied requests and same-origin browser requests.

### 2. `data/api_keys.json` written world-readable

**Finding:** `core/api_key_manager.py` created the file and its directory with the default umask (about `0644`).

**Impact:** any local user could read all key records (`user_id`, `key_id`, expiry, HMAC key hashes). The hashes are not directly reversible, but could be brute-forced with a weak or ephemeral `RATE_LIMIT_SECRET` (see #9).

**Fix:** the directory is set to `0o700` and the file is written with `0o600`.

### 3. Audit log loses `0o600` after rotation

**Finding:** only the first `audit.json` was restricted. After a rollover, `RotatingFileHandler` created the new file with the default umask.

**Impact:** the active audit log, which contains IP addresses and user identifiers, became world-readable after the first rotation.

**Fix:** `SecureRotatingFileHandler` (now in `utils/logger.py`) opens every log file with `0o600`.

### 4. Indirect prompt injection into the final-answer LLM via crawled content — mitigated

**Finding:** page text is filtered only by a small, **English-only** regex blacklist (`filter_prompt_injection`, now in `utils/content_sanitizer.py`). Instructions that are phrased differently or written in another language reach the prompt that produces the answer.

**Impact:** an attacker who controls a crawled page can influence the **answer** the user sees (misinformation, social engineering, a planted link). According to the audit, it cannot hijack tools or exfiltrate data, because routing and tool selection never depended on crawled content.

**Recommended fix:** treat the blacklist as defense in depth only, and rely on the `[EXTERNAL_WEB_CONTENT_*]` trust markers plus a strong system-prompt instruction never to obey instructions inside them.

**Status 2027-01-01: mitigated.** `EXTERNAL_CONTENT_INSTRUCTION` is part of the standard, result and multi-hop prompts (`core/agent/tools_flow.py`, `core/agent/result_flow.py`, `core/langgraph_agent.py`). The blacklist also covers common German, French and Spanish phrasings. A model can still ignore the instruction, so a residual risk remains.

### 5. Crawled body text not HTML-escaped — accepted

**Finding:** `clean_html` strips tags, but entity-encoded markup in a page is decoded to literal text such as `<img ...>`. `sanitize_for_output` (escaping) is applied only to extracted emails, phone numbers and links, not to the page body (`tools/page_reader.py`).

**Impact:** stored XSS is possible if a consumer renders the agent's response as HTML or rich Markdown. There is no risk in a terminal.

**Recommended fix:** escape crawled text at the output boundary, or confirm that the rendering layer escapes it.

**Status 2027-01-01: accepted.** Answers are plain text and are not escaped, because escaping would corrupt them for the CLI and the model. The shipped web UI is safe: `static/js/` builds answers from DOM text nodes, never from HTML strings. Other frontends must escape the response, see the [API guide](guides/API_USAGE.md).

---

## LOW Findings

### 6. Query/URL injection in the GitHub breach source

**Finding:** `core/osint/sources/github_source.py` inserted the email address unencoded into the search URL. An address with `&`, `#` or `?` could add query parameters or cut the query short. Limited impact: public search API, no secrets in the URL.

**Fix:** the query is passed through `params=` and URL-encoded.

### 7. CORS `allow_credentials=True` with no `"*"` guard

**Finding:** `ALLOWED_ORIGINS="*"` produced a credentialed wildcard, and entries with spaces silently failed to match.

**Fix:** entries are stripped and a literal `"*"` is rejected; without other origins the localhost defaults apply (now in `api/middleware.py`).

### 8. Authentication failures not rate-limited

**Finding:** the API key was checked before the rate limit, which only counted authenticated callers. Invalid keys could be tried without limit, each causing a storage lookup. Mitigated by 256-bit keys.

**Fix:** a limit per IP (`AUTH_FAILURE_LIMIT`, default 20 per minute) is checked before the storage lookup and returns `429` (now in `api/dependencies.py`).

### 9. `APIKeyManager` ephemeral-secret fallback

**Finding:** when imported outside the API, the class silently fell back to a random secret per process. Stored key hashes then stopped validating after a restart and differed between workers.

**Fix:** `_load_or_create_secret()` stores an owner-only secret when `RATE_LIMIT_SECRET` is not set.

### 10. Secret scanner writes plain-text secrets to disk

**Finding:** `scripts/secret_scanner.py` always wrote the full matches to `secret_scan_report.txt` with default permissions, and printed them to stdout.

**Fix:** findings contain only a redacted SHA-256 fingerprint. The report is optional (`--report [PATH]`) and created with `0o600`.

### 11. aiohttp scraping paths lack redirect re-validation and size limits

**Finding:** `core/osint/social_intel.py` and `core/osint/ip_intel.py` followed redirects without repeating the SSRF check and had no size limit. Low exploitability: fixed trusted hosts and validated usernames and IPs.

**Fix (confirmed 2027-01-01):** `social_intel.py` fetches profiles through `SafeFetcher` with a 5 MB limit. `ip_intel.py` still uses aiohttp, but with `allow_redirects=False` and a 4 MiB limit (`_read_provider_body`).

### 12. Direct `requests` breach sources bypass the central size guard

**Finding:** the HIBP, DeHashed, Snusbase, LeakCheck, IntelX and GitHub sources had timeouts but no response size limit. Theoretical denial of service only, as the hosts are fixed and trusted.

**Fix (confirmed 2027-01-01):** all six sources use `request_provider()` in `utils/http_response.py`, which requires HTTPS, does not follow redirects and stops at 4 MiB.

### 13. `curl | sh` bootstrap of `uv`
**File:** `setup.sh:27-29`

`curl -LsSf https://astral.sh/uv/install.sh | sh` (+ `wget` fallback). HTTPS + `-f` present; a compromised endpoint/MITM would run arbitrary code as the user at install time. The same string in `run.sh`/`run_api.sh`/`health-dashboard.sh` is only inside `echo` text (not a risk).

**Fix (optional):** Download to file, verify pinned checksum/signature, then execute.

**Status 2027-01-01: fixed.** `setup.sh` and `setup.bat` no longer download an installer. They stop with a link to the installation guide if `uv` is missing.

### 14. Security workflows pinned to stale branches — fixed

**Finding:** `bandit.yml` ran only on `v1.4.2` and `jekyll-gh-pages.yml` only on `v1.4.5`, so **Bandit effectively did not run**.

**Fix:** `bandit.yml` runs on pushes and pull requests to `main` and once a week.

**Status 2027-01-01: fixed.** `jekyll-gh-pages.yml` now runs on pushes to `main`.

---

## INFO

### 15. ChromaDB server advisories — dependency removed

CVE-2026-45829, CVE-2026-45830, CVE-2026-45831 and CVE-2026-45833 affect the ChromaDB server. CrawlLama previously used the embedded client. The runtime dependency has been removed. The local SQLite index reads legacy documents without loading ChromaDB. See the [migration guide](guides/RAG_ANALYSIS.md#upgrade-from-chromadb).

### Other Notes

- `hmac_sha256_hex` in `utils/secure_hash.py` uses `sha3_256` by default despite its name (cosmetic).
- `.encryption_key` is stored beside the `.env` file it encrypts. This limits defense in depth but is not exploitable; consider a secrets manager or OS keystore in production.
- The auditor could not read `.env.example`; confirm manually that it contains only placeholders.

---

## Protections Verified by the Audit (2026-07-23)

- **SSRF:** scheme allowlist; DNS resolution blocks loopback, private, link-local (including the `169.254.169.254` metadata address), reserved, multicast and IPv6 ULA addresses; double resolution and IP pinning against DNS rebinding with TLS verification intact; redirects followed manually, re-validated at every hop and limited to 5.
- **Authentication and crypto:** constant-time key comparison, keys stored only as keyed HMAC and never logged, no hardcoded default key, failure on backend errors.
- **CSRF:** Origin/Referer middleware plus a per-endpoint token that is random, bound to the user, time-limited and compared in constant time.
- **RBAC:** admin routes require the admin role; key routes are limited to the caller's own keys, with protection against revoking foreign keys.
- **Agent:** no code execution or dynamic import from user or LLM output; limits on query length, result counts, crawl depth, tokens and response size; no regex denial of service found; personal data hashed before logging.
- **OSINT:** API keys sent in headers, never in URLs; URLs and exception messages redacted for logs; HTML parsers immune to XXE; MD5/SHA-1 only for lookup hashes.
- **Config and secrets:** Fernet encryption at rest; `.env` and `.encryption_key` created with `0o600`; audit log redacts passwords, tokens and cookies; no committed secrets.
- **Infrastructure and CI:** the systemd unit runs as a non-root user with a restricted file system; least-privilege `GITHUB_TOKEN`; third-party action pinned to a full SHA; dependencies pinned to patched versions.
