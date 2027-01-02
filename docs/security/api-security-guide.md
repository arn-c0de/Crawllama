# API Security Hardening Guide

> **Status:** Current | **Version:** v1.4.12 | **Last Updated:** 2027-01-01 | **Last Reviewed:** 2027-01-01

How CrawlLama's FastAPI layer is protected, and how to configure it. All endpoints and response fields are listed in [API_USAGE.md](../guides/API_USAGE.md).

| Control | Code |
|---------|------|
| Middleware (headers, Origin check, audit, body limit, hosts, CORS) | `api/middleware.py` |
| Authentication, roles, CSRF tokens and rate limits per endpoint | `api/dependencies.py` |
| Startup checks, development-mode guard | `api/startup.py`, `api/security_config.py` |
| Per-principal sessions | `api/sessions.py` |
| Managers | `core/csrf_manager.py`, `core/rbac_manager.py`, `core/audit_logger.py`, `core/api_key_manager.py`; their Redis, memory and file backends are in `core/security_storage.py` |

The middleware order ensures that `429` rate-limit and CSRF `403` responses are audited and still carry security and CORS headers.

---

## Authentication

Send the key in the `X-API-Key` header. Two kinds of keys are accepted:

- The bootstrap key `CRAWLLAMA_API_KEY`. It gets the `admin` role at startup.
- Managed keys from `/admin/api-keys/*`. They act for the principal (`user_id`) they were issued to, so roles, key listing and revocation follow the owner.

Failed attempts are limited per client IP: after `AUTH_FAILURE_LIMIT` failures (default 20) within a minute, further requests get `429`.

`/`, `/api`, `/health`, `/docs`, `/redoc` and `/openapi.json` need no key.

## CSRF Protection

Two independent checks apply outside development mode:

1. **Origin/Referer:** every `POST`, `PUT`, `PATCH` and `DELETE` request needs an `Origin` or `Referer` header that matches `ALLOWED_ORIGINS` or the server's own origin. This includes `/query` and `/osint/*`. Only `POST /csrf-token` also works without these headers.
2. **Token:** the endpoints below also need a token from `POST /csrf-token` in the `X-CSRF-Token` header. A token is bound to the API key that requested it and expires after one hour. Each key has one current token; requesting a new one replaces it.

Endpoints that require a token:

- `/plugins/{name}/load`, `/unload` and `/reload`
- `/cache/clear`
- `/session/save`, `/load` and `/clear`
- `PATCH /config`
- `POST /memory/remember`, `DELETE /memory/forget`
- `/admin/roles/assign`, `/admin/roles/revoke`
- `/admin/api-keys/generate`, `/rotate` and `/revoke/{key_id}`

Queries through `/query`, `/query-adaptive`, `/osint/query` and `/osint/company` can change long-term memory only with a valid token and a `user` or `admin` role. Ordinary queries and memory reads are available to all authenticated callers.

## Roles (RBAC)

| Role | Access |
|------|--------|
| `admin` | Everything, including `/config`, `/cache/clear`, plugin load/unload/reload, `/admin/roles/*`, `/admin/audit/*` and `/admin/api-keys/generate` |
| `user` | Queries plus `/memory/remember`, `/memory/forget` and `/session/save`, `/load`, `/clear` |
| `read_only` | Queries and read endpoints; the default for principals without an assigned role |

Higher roles inherit the permissions of lower ones. Every role can read its own role and rotate, list and revoke its own keys.

| Endpoint | Role | Body |
|----------|------|------|
| `GET /admin/roles/me` | any | – |
| `POST /admin/roles/assign` | admin | `{"api_key_to_manage": "user-api-key", "role": "user"}` |
| `GET /admin/roles/list` | admin | – |
| `GET /admin/roles/stats` | admin | – |
| `DELETE /admin/roles/revoke` | admin | `{"api_key_to_revoke": "user-api-key"}` |

When Redis holds roles or CSRF tokens, an outage returns HTTP 503 for operations that require that store. In strict mode, an explicit `REDIS_URL` must be reachable at startup. With `REDIS_URL` empty or unset, strict mode uses local storage for new installations. Existing key stores that were migrated to Redis still require an explicit Redis URL. Local roles and tokens are lost on restart.

## Sessions and Memory per Principal

Every principal has its own conversation session (history, search results, loaded pages) in `data/sessions/` and its own memory store. Clients cannot view or continue another principal's results, and follow-up answers are not shared through the response cache. The bootstrap key and development mode share one memory store.

`POST /session/save`, `/session/load` and `/session/clear` require the `user` role and a CSRF token.

## Rate Limiting and Request Size

- `RATE_LIMIT` (default 60 requests per minute) applies per principal, across all of its keys. It is counted in memory, separately in each process.
- When Redis is reachable at startup, a shared token bucket adds limits per endpoint: `/query` 10, `/osint/query` and `/osint/company` 5, `/memory/remember` 30, all others 60 requests per minute. Responses then carry `X-RateLimit-*` headers.
- Request bodies over 128 KiB are rejected with `413`.
- Reading a request body has a 15-second total deadline. Until their responses
  start, up to 64 requests per API process can hold body-reading slots, with
  up to eight per client IP as reported by the ASGI server. Slow bodies receive
  `408`, the per-client limit returns `429`, and process overload returns
  `503`. Capacity responses include `Retry-After`.
- Managed API-key checks run off the event loop. Up to four checks run at
  once and up to 32 can be admitted per process, including waiting checks.
  In-flight checks temporarily count against the source IP's failed-login
  budget. Checks that finish successfully release that reservation.
- Serialized agent, memory, configuration and plugin operations share a
  budget of 128 admitted operations per API event loop, with up to 32 for
  any one shared resource. Each principal gets up to 12 agent and memory
  operations in flight. Agent and cache statistics share four places in the
  agent queue. Overload returns `503` with `Retry-After`.
- Chat streams are limited to four per chat, eight per principal and 64 per
  process. At capacity, new streams receive `429` with `Retry-After`.
- A dispatched worker keeps its slot until it exits, even if the request
  has disconnected. Cancellation releases the slot immediately while an
  operation is still waiting for its resource lock.
- The web chat admits up to two pending answers per principal and 32 per API
  process. At capacity, it returns `429` with `Retry-After`.
- Up to four response streams per chat and 64 per API process may be open.
  At capacity, new streams receive `429` with `Retry-After`. An NDJSON
  write that blocks for 15 seconds closes the connection. The background
  answer can still finish and be saved.
- Chat transcripts are limited to 4 MiB each and 64 MiB total per principal.
  When an update would exceed the available space, the existing transcript is
  preserved. Clearing or deleting chats frees transcript space.
- The crawler bounds its robots.txt cache, failed-host records and active
  per-host rate-limit reservations. A failed hostname becomes eligible for
  another lookup after its cooldown.
- Web crawls reserve a per-host slot for each redirect hop and retry. A
  robots.txt response such as HTTP `429` blocks crawling while that response
  is cached. A missing file (`404` or `410`) permits crawling without rules.
- The crawler's HTTP client and the fixed provider helpers use explicitly
  supplied authentication and ignore the local `.netrc` file.

## Cloud Model Transport

The OpenAI, Anthropic and Groq SDK connections block redirects and accept up
to 16 MiB per reply. They request uncompressed replies to enforce the limit
before decoding. Cloud endpoints and custom remote gateways require HTTPS.
Explicit HTTP endpoints on loopback remain available for local compatibility
servers when Tor is off. In Tor mode, the SDK transport uses the configured
SOCKS proxy with remote DNS. The Arena Anthropic judge uses the same transport.

## Audit Log

`logs/audit.json` holds one JSON object per line. It rotates at 10 MB with 10 backups, and every file is readable only by its owner (`0o600`). Requests to `/`, `/health` and the API docs are not logged.

Client addresses are masked in new audit entries and in admin API responses, including responses that read old entries. Audit files created before this change may contain full client addresses.

The API writes four event types:

- `api_request`: every other request, with endpoint, status code and duration. Rejected logins also appear here with status code `401`.
- `authentication` (failures only): missing or invalid API key, with the client IP but never the key.
- `authorization` (failures only): the role is too low for the endpoint.
- `security`: API keys generated, rotated or revoked.

```json
{
  "event_id": "unique-id",
  "timestamp": "2026-02-10T12:00:00+00:00",
  "event_type": "api_request",
  "action": "POST /query",
  "user_id": "user_hash...",
  "status": "success",
  "ip_address": "***REDACTED***",
  "endpoint": "/query",
  "method": "POST",
  "status_code": 200,
  "response_time": 0.123,
  "error": null,
  "metadata": {}
}
```

Secrets in `error` and `metadata` are redacted. Admin endpoints:

- `GET /admin/audit/logs` with the filters `event_type`, `user_id`, `status` and `limit` (default 100, maximum 1000), newest events first
- `GET /admin/audit/stats`

## API Key Management

- At most 5 active keys per user. Keys expire after 90 days by default (`expiry_days`: 0 = no expiry, maximum 365).
- Only keyed hashes are stored, in Redis or in `data/api_keys.json` (`0o600`).
- The local key file is capped at 16 MiB. Issuing new keys reserves the
  final 1 MiB for updates to existing records. The API checks the current
  key status on every request and records `last_used` at most once per minute.
- Rotation creates a new key and leaves the old one active until you revoke it. The new key never outlives the expiry date of the old one. The bootstrap key cannot be rotated here; change `CRAWLLAMA_API_KEY` instead.
- An administrator can identify a managed account for role changes using any of its issued keys, including revoked or expired keys. Only active and unexpired keys can authenticate.

| Endpoint | Role | Result |
|----------|------|--------|
| `POST /admin/api-keys/generate` | admin | `api_key`, `key_id`; body `{"user_id": "optional", "expiry_days": 90}` |
| `POST /admin/api-keys/rotate` | any (managed keys) | `new_api_key`, `new_key_id` |
| `GET /admin/api-keys/list` | any | Metadata of your own keys |
| `DELETE /admin/api-keys/revoke/{key_id}` | any | Revokes your own key; admins can revoke any key |

A new key is shown only once.

**Rotation workflow:** rotate, update your applications, verify the new key, then revoke the old key by its `key_id`.

**Moving to Redis:** CrawlLama imports existing file-backed records, preserves revocations from either store and uses the earlier expiration when both stores contain the same key. Keep the `api_keys.json.redis` marker beside the key file on the same persistent volume. After migration, managed-key authentication and administration require Redis. The original file remains available for backup.

## Headers and CORS

- **Content-Security-Policy:** `default-src 'self'`, scripts only from `'self'` (no `'unsafe-inline'`), `object-src 'none'`, `base-uri 'self'`, `form-action 'self'`, `frame-ancestors 'none'`. Inline styles are allowed. `/docs` and `/redoc` get a looser policy so their scripts from `cdn.jsdelivr.net` can load.
- **Over HTTPS only:** `upgrade-insecure-requests` and `Strict-Transport-Security`.
- **Other headers:** `X-Content-Type-Options: nosniff`, `X-Frame-Options: DENY`, `X-XSS-Protection`, `Referrer-Policy: strict-origin-when-cross-origin`, `Permissions-Policy`, and `Cache-Control: no-store` on protected responses.
- **CORS:** only origins from `ALLOWED_ORIGINS`, and only the request headers `Content-Type`, `Authorization`, `X-API-Key`, `X-CSRF-Token` and `X-Requested-With`.

## Startup Checks

| Condition | Result |
|-----------|--------|
| `RATE_LIMIT_SECRET` missing outside development mode | Startup refused |
| Documented placeholder used as `CRAWLLAMA_API_KEY` or `RATE_LIMIT_SECRET` | Startup refused |
| `ALLOWED_HOSTS` contains `*` | Startup refused |
| Development mode with a non-loopback bind host in the environment | Startup refused |
| `CRAWLLAMA_API_KEY` or `RATE_LIMIT_SECRET` shorter than 32 characters, or both values identical | Error logged; startup refused with `SECURITY_STRICT_MODE=true` |
| Development mode enabled with `SECURITY_STRICT_MODE=true` | Startup refused |
| Remote Redis without verified TLS with `SECURITY_STRICT_MODE=true` | Configuration rejected before the API connects |
| Configured Redis unavailable with `SECURITY_STRICT_MODE=true` | Startup refused |
| Bootstrap admin role cannot be written with `SECURITY_STRICT_MODE=true` | Startup refused |
| `ALLOWED_ORIGINS` contains `*` | Error logged, wildcard ignored |
| `CRAWLLAMA_API_KEY` missing | Startup refused in strict mode; otherwise a temporary key is generated |
| `ALLOWED_HOSTS`, `ALLOWED_ORIGINS` or `REDIS_URL` missing | Warning, defaults are used |

## Configuration

| Variable | Required | Purpose |
|----------|----------|---------|
| `CRAWLLAMA_API_KEY` | Production | Bootstrap admin key, at least 32 characters |
| `RATE_LIMIT_SECRET` | Outside development mode | Hashes API keys, principals and rate-limit identities |
| `ALLOWED_HOSTS` | Production | Accepted `Host` names, comma-separated (default `localhost,127.0.0.1`) |
| `ALLOWED_ORIGINS` | Production | Browser origins, comma-separated (default: localhost on ports 3000 and 8000) |
| `RATE_LIMIT` | No | Requests per minute and principal (default 60) |
| `AUTH_FAILURE_LIMIT` | No | Failed logins per minute and IP (default 20) |
| `HMAC_KEY` | Recommended | Hashes personal data and session file names; falls back to `.encryption_key` |
| `REDIS_URL` | Recommended for several processes | Shared security state. Set it empty for local storage. |
| `SECURITY_STRICT_MODE` | Recommended | Enabled in the example environment and systemd service. Requires separate API and rate-limit secrets of at least 32 characters and verified TLS for remote Redis and Ollama. |
| `CRAWLLAMA_CONFIG_READ_ONLY` | No | `true` rejects `PATCH /config` with `403` |
| `CRAWLLAMA_DEV_MODE` | Never in production | See below |

Use `rediss://` for remote Redis. The security stores and distributed rate limiter require certificate and hostname verification for TLS. For a private CA, supply the CA bundle with the `ssl_ca_certs` URL option. For local Redis in strict mode, a loopback address, `localhost` or a Unix socket can use an unencrypted connection.

In strict mode, Ollama requests also require verified HTTPS when the configured URL points off the machine. Plain HTTP is supported for `localhost` and loopback addresses.

Production example:

```bash
# .env
CRAWLLAMA_API_KEY=                 # generate your own, placeholders are rejected
RATE_LIMIT_SECRET=                 # generate your own
HMAC_KEY=                          # generate your own
ALLOWED_HOSTS=yourdomain.com,www.yourdomain.com
ALLOWED_ORIGINS=https://yourdomain.com,https://www.yourdomain.com
RATE_LIMIT=60
REDIS_URL=redis://localhost:6379/0
SECURITY_STRICT_MODE=true
CRAWLLAMA_DEV_MODE=false
```

### Development Mode

Set `CRAWLLAMA_DEV_MODE=true` and `SECURITY_STRICT_MODE=false` for local development. Development mode turns off API key, CSRF and role checks for direct loopback requests with a loopback host header. Browser requests using this mode must be same-origin. A frontend served on a different port can authenticate with an API key through the configured CORS policy.

### systemd Deployment

The shipped unit (`deployment/crawllama.service`) runs under the dedicated `crawllama` system user and group. Create that account before enabling the unit. Make the application and virtual environment readable and executable by the service account, with write access limited to `/opt/crawllama/data` and `/opt/crawllama/logs`. For an existing installation under `www-data`, migrate the ownership of those runtime directories during the service upgrade.

Provision Python and the API dependencies from `/opt/crawllama` with `UV_PYTHON_INSTALL_DIR=/opt/crawllama/python uv sync --locked --extra api --managed-python`. The service uses `ProtectHome=true`, so the executable resolved by `readlink -f .venv/bin/python` must live in a location the service can read, such as `/opt/crawllama/python` or `/usr/bin`. If an existing virtual environment points into a home directory, move it aside and recreate it before starting the service.

Set `CRAWLLAMA_API_KEY`, `RATE_LIMIT_SECRET`, a dedicated `HMAC_KEY` and any provider credentials in the root-owned, mode-0600 file `/etc/crawllama/crawllama.env`. The unit loads this file through systemd and disables loading the project's `.env`. The `HMAC_KEY` lets the service derive private identifiers without creating a key in the read-only installation directory. Preserve the existing HMAC key value during a migration when stored identifiers must remain stable. Keep development mode disabled. The unit uses route-template logging and serves `config.json` read-only. Edit it on the host and restart the service to apply changes.

## Examples

```bash
API=http://localhost:8000

# Check your role
curl "$API/admin/roles/me" -H "X-API-Key: $API_KEY"

# Get a CSRF token, then use it for a protected request (here: rotate a managed key)
CSRF_TOKEN=$(curl -s -X POST "$API/csrf-token" -H "X-API-Key: $API_KEY" | jq -r '.csrf_token')
curl -X POST "$API/admin/api-keys/rotate" \
  -H "X-API-Key: $API_KEY" \
  -H "X-CSRF-Token: $CSRF_TOKEN" \
  -H "Origin: $API"

# Query failed requests in the audit log (admin)
curl "$API/admin/audit/logs?event_type=api_request&status=failure&limit=50" -H "X-API-Key: $ADMIN_KEY"
```

## Tests

`uv run pytest tests/security/ -v` runs all security tests:

| Area | Test modules in `tests/security/` |
|------|-----------------------------------|
| CSRF, roles, managed keys | `test_csrf_protection.py`, `test_rbac.py`, `test_managed_key_principal.py`, `test_api_key_hashing.py`, `test_api_key_storage.py` |
| Sessions, stores, files | `test_principal_sessions.py`, `test_security_store_outages.py`, `test_private_file_permissions.py`, `test_config_redaction.py` |
| Middleware, headers, limits | `test_middleware_order.py`, `test_security_headers.py`, `test_request_body_limit.py`, `test_app_rate_limiting.py`, `test_redis_rate_limiting.py`, `test_memory_exhaustion.py`, `test_memory_store_limits.py` |
| SSRF and outgoing requests | `test_ssrf_protection.py`, `test_ssrf_special_ranges.py`, `test_osint_domain_ssrf.py`, `test_redirect_validation.py`, `test_provider_http.py` |
| Untrusted input and content | `test_query_input_sanitization.py`, `test_xss_protection.py`, `test_path_traversal.py`, `test_prompt_injection.py`, `test_prompt_injection_bypass.py`, `test_redos_crawled_content.py`, `test_terminal_escape_injection.py` |

## Related Documentation

- [SECURITY.md](../../.github/SECURITY.md): security policy and vulnerability reporting
- [Security audit of 2026-07-23](../SECURITY_AUDIT_2026-07-23.md)
- [SECRET_LEAK_RESPONSE.md](SECRET_LEAK_RESPONSE.md): runbook for leaked secrets
