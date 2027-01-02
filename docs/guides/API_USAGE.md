# CrawlLama API Usage Guide

> **Status:** Current | **Version:** v1.4.12 | **Last Updated:** 2027-01-01 | **Last Reviewed:** 2027-01-01

REST API reference with examples. Hardening details are in the [API Security Guide](../security/api-security-guide.md).

## Table of Contents

- [Quick Start](#quick-start)
- [Authentication](#authentication)
- [Rate Limiting](#rate-limiting)
- [Endpoints](#endpoints)
  - [Health & Info](#health--info)
  - [Query Endpoints](#query-endpoints)
  - [Web UI and Chats](#web-ui-and-chats)
  - [Local Documents](#local-documents)
  - [Memory Store](#memory-store)
  - [Cache Management](#cache-management)
  - [Session Management](#session-management)
  - [Configuration](#configuration)
  - [Plugins & Tools](#plugins--tools)
  - [OSINT](#osint)
  - [Security & Admin](#security--admin)
- [Error Handling](#error-handling)
- [Client Examples](#client-examples)
- [Environment Variables](#environment-variables)
- [Troubleshooting](#troubleshooting)

---

## Quick Start

```bash
./run_api.sh                          # Linux/macOS
run_api.bat                           # Windows
uv run --extra api python app.py      # manually
./run_api.sh --no-ui                  # REST API only, without the web UI
```

The server binds to `127.0.0.1:8000` by default (change it with `CRAWLLAMA_HOST` / `CRAWLLAMA_PORT`). If the port is in use, the server takes the next free one (up to 19 above) and prints the address at startup.

- Web interface: http://localhost:8000 (with `--no-ui` or `CRAWLLAMA_NO_UI=true`, `/` returns the API information as JSON and `/static` is not served; all API endpoints stay available)
- Local API reference: http://localhost:8000/docs (`/redoc` also opens the reference)
- OpenAPI JSON for API clients: http://localhost:8000/openapi.json

Outside development mode, `RATE_LIMIT_SECRET` must be set in `.env` or the server refuses to start. Use HTTPS in production.

---

## Authentication

Set `CRAWLLAMA_API_KEY` in `.env` (at least 32 random characters, for example from `secrets.token_urlsafe(32)`) and send it in the `X-API-Key` header:

```bash
curl -H "X-API-Key: your-key" http://localhost:8000/stats
```

This bootstrap key receives the `admin` role at startup. Further keys are issued through [API key management](#api-key-management). Without `CRAWLLAMA_API_KEY` the server generates a temporary key for the session.

### Headers for write requests

| Header | Required for |
|--------|--------------|
| `X-API-Key` | Every endpoint except `GET /`, `/api`, `/health`, `/docs`, `/redoc`, `/openapi.json` and `/dev/api-key` |
| `Origin` or `Referer` | Every `POST`/`PATCH`/`DELETE` request, **including `/query` and `/osint/*`**. Only `/csrf-token` works without it. The value must be the API's own origin or listed in `ALLOWED_ORIGINS` |
| `X-CSRF-Token` | All endpoints marked "CSRF" in the table below. Get the token from `POST /csrf-token` |

A missing or invalid `Origin`/`Referer` or CSRF token returns `403`. Browsers send `Origin` themselves; scripts must set it:

```bash
TOKEN=$(curl -s -X POST http://localhost:8000/csrf-token -H "X-API-Key: your-key" \
  | python3 -c 'import json,sys; print(json.load(sys.stdin)["csrf_token"])')

curl -X POST http://localhost:8000/session/save \
  -H "X-API-Key: your-key" \
  -H "Origin: http://localhost:8000" \
  -H "X-CSRF-Token: $TOKEN"
```

The remaining curl examples omit `Origin` and `X-CSRF-Token` for brevity and assume development mode.

### Roles

Roles are hierarchical (`admin` > `user` > `read_only`). A principal without an assigned role is `read_only`.

| Access | Endpoints |
|--------|-----------|
| Any valid key | `GET /stats`, `/security-info`, `/context/status`, `/cache/stats`, `/memory`, `/memory/stats`, `/memory/recall/{category}`, `/plugins`, `/tools`, `/admin/roles/me`, `/admin/api-keys/list`; `POST /query`, `/query-adaptive`, `/osint/query`, `/osint/company`, `/csrf-token` |
| Any valid key + CSRF | `POST /admin/api-keys/rotate`, `DELETE /admin/api-keys/revoke/{key_id}` |
| `user` + CSRF | `POST /memory/remember`, `DELETE /memory/forget`, `POST /session/save`, `/session/load`, `/session/clear` |
| `admin` | `GET /config`, `/admin/roles/list`, `/admin/roles/stats`, `/admin/audit/logs`, `/admin/audit/stats` |
| `admin` + CSRF | `PATCH /config`, `POST /cache/clear`, `POST /plugins/{name}/load`, `/unload` and `/reload`, `POST /admin/roles/assign`, `DELETE /admin/roles/revoke`, `POST /admin/api-keys/generate` |

- **Isolation:** each principal has its own conversation session (history, search results, loaded pages) and its own memory store. Follow-up answers are not shared through the response cache. The bootstrap key and development mode share one memory store.
- **Managed keys** act for the principal (`user_id`) they were issued to: roles, key listing and revocation follow the owner.

### Development Mode

`CRAWLLAMA_DEV_MODE=true` bypasses API key, role, CSRF and origin checks, but only for direct loopback requests (`127.0.0.1` / `::1`) with a loopback `Host`, no forwarding headers and no foreign browser origin. All other clients need full authentication. The server refuses to start when development mode is combined with a non-loopback bind host.

**Never use it in production.**

---

## Rate Limiting

- **Per principal:** 60 requests per minute (`RATE_LIMIT`), shared by all endpoints and by all keys of the principal.
- **Failed logins:** 20 per minute and IP address (`AUTH_FAILURE_LIMIT`).
- **Per endpoint**, additionally, when Redis was available at startup:

| Endpoint | Limit per minute |
|----------|------------------|
| `/query` | 10 |
| `/osint/query`, `/osint/company`, `/osint/company/history`, `/osint/company/history/coverage` | 5 each |
| `/memory/remember` | 30 |
| All others, including `/query-adaptive` | 60 each |

With Redis, responses carry `X-RateLimit-Limit`, `X-RateLimit-Remaining` and `X-RateLimit-Reset`. A per-endpoint `429` adds a `Retry-After` header and the fields `retry_after` and `reset_at`.

---

## Endpoints

### Health & Info

| Endpoint | Returns |
|----------|---------|
| `GET /` | Web interface (HTML) |
| `GET /api` | Name, version and documentation links |
| `GET /health` | `status` (`healthy` or `degraded`), `timestamp`, `version` and `components`: `agent`, `multihop_agent`, `memory_store`, `system_monitor`, `performance_tracker`, each `healthy` or `unavailable` |
| `GET /stats` | `agent_stats` (tools, model, cache, RAG), `resource_stats` (system, performance) and `uptime` in seconds |
| `GET /security-info` | Rate limit, size limits, roles and enabled security features |
| `GET /context/status` | `max_tokens`, `model` and `encoding` of the context manager |

`/stats` shares the agent queue with queries, so a long query can delay it. Use `/health` for a lightweight availability check.

---

### Query Endpoints

> Answers are plain text and can contain text from web pages. Escape them before you insert them into HTML (for example with `textContent`).

Requests sharing an agent run in sequence within each API process. Memory operations
for a different user can proceed independently. If the server cancels a queued task,
the pending operation is skipped. A synchronous operation that has already started
can still finish and save changes. Check the current state before retrying a write
after a timeout. During graceful shutdown the API waits for dispatched workers
before closing shared services.

#### `POST /query` - Submit Query

```bash
curl -X POST http://localhost:8000/query \
  -H "X-API-Key: your-key" \
  -H "Content-Type: application/json" \
  -d '{"query": "Compare Python vs JavaScript for web development", "use_multihop": true, "max_hops": 3}'
```

| Field | Type | Default | Description |
|-------|------|---------|-------------|
| `query` | string | required | Question, up to 5000 characters |
| `use_tools` | boolean | `true` | `false` skips search tools, page retrieval and multi-hop reasoning. The configured model can still receive the question and saved context |
| `use_multihop` | boolean | `false` | Use [multi-hop reasoning](LANGGRAPH_GUIDE.md) |
| `max_hops` | integer | `3` | Maximum reasoning hops, 1-5 |
| `stream` | boolean | `false` | Reserved, has no effect yet |

**Response:**
```json
{
  "answer": "Python is a high-level programming language...",
  "confidence": 0.92,
  "steps": 3,
  "search_queries": ["python programming", "python features"],
  "reasoning_path": ["Router: starting multi-hop search", "Step 1: Initial search completed"],
  "elapsed_time": 2.45,
  "cached": false
}
```

`confidence`, `steps`, `search_queries` and `reasoning_path` are `null` unless multi-hop reasoning ran. Requests about the session, the memory store or local documents always use the standard agent.

With tools disabled, `quelle 2` lists the saved title and URL. A question such as
`Summarize source 2` uses that source's saved snippet and matching cached page.
A leading `<` requests the same behavior even when tools are enabled.

#### `POST /query-adaptive` - Adaptive Query

The [Adaptive Hopping System](ADAPTIVE_HOPS.md) selects the agent by query complexity and escalates when confidence is low.

| Field | Type | Default | Description |
|-------|------|---------|-------------|
| `query` | string | required | Question, up to 5000 characters |
| `use_tools` | boolean | `true` | `false` forces one direct attempt, even with `force_complexity` set to `high` |
| `force_complexity` | string | `null` | `low`, `mid` or `high`; overrides the automatic detection |
| `enable_escalation` | boolean | `true` | Allow escalation to a stronger agent |

**Response:** `answer`, `confidence`, `strategy` (`complexity`, `agent_type`, `use_multihop`, `use_tools`, `max_hops`, `reasoning`) and `metadata` (`complexity_analysis`, `resource_status`, `attempts`, `escalation_history`, `elapsed_time`, optionally `fallback` and `degraded`: the computer was busy and a simpler strategy was used). Multi-hop answers also fill `steps`, `search_queries` and `reasoning_path`.

---

### Web UI and Chats

The web UI at `/` uses these endpoints. Chats belong to the calling principal.
Run the web UI and `/chats` on a single API worker. Live answers, stream reconnections and stop requests use the same process. The bundled launcher uses one worker. For a custom deployment, use `uvicorn app:app --workers 1` and direct all chat requests to that instance.

| Endpoint | Role | Purpose |
|---|---|---|
| `GET /chats` | any | List chats, newest first |
| `GET /chats/search?q=text` | any | Find chats by the text of their messages |
| `POST /chats` | user | Create an empty chat |
| `GET /chats/{id}` | any | Chat with all messages |
| `PATCH /chats/{id}` | user | Change `title`, `pinned` or `folder` (empty: no folder) |
| `DELETE /chats/{id}`, `DELETE /chats` | user | Delete one or all chats |
| `POST /chats/{id}/messages` | user | Ask a question (streamed, see below) |
| `POST /chats/{id}/messages/{message_id}/version` | user | Show another version of a replaced question: `{"index": 0}`. Returns the chat |
| `GET /chats/{id}/events` | any | Follow an answer in progress |
| `POST /chats/{id}/stop` | user | Stop an answer. An Ollama call ends at once, a download or cloud request finishes first |
| `POST /chats/{id}/clear` | user | Remove messages and context |
| `GET /chats/{id}/context` | any | Context usage |
| `GET /chats/{id}/messages/{message_id}/report?format=md` | any | Export an answer (`md` or `txt`) |
| `GET /webui/state` | any | Role, model and version for the page |
| `POST /webui/login`, `DELETE /webui/login` | any | Keep this browser signed in for 30 days, or sign it out |
| `GET /webui/system` | any | Load of the computer and uptime; does not wait for an answer in progress |
| `GET /webui/models`, `POST /webui/model` | admin | List models (installed ones with size and capabilities) or switch |
| `POST /webui/model/unload` | admin | Free the memory of the Ollama model |
| `GET /webui/settings`, `PUT /webui/settings` | admin | Read or change settings in `config.json` |
| `POST /webui/restart` | admin | Load `config.json` again and restart agents and plugins |
| `POST /webui/plugin-command` | admin | Run a plugin command |
| `GET /webui/osint-terms`, `POST /webui/osint-terms/accept` | any / admin | Terms of use for OSINT lookups |

`POST /chats/{id}/messages` takes `text`, `mode` (`auto`, `low`, `mid`, `high`, `offline`) and optionally `replace_from`, the ID of an earlier question that is replaced together with everything after it. What was replaced stays available: the new question has `version` (`index`, `count`, up to 5), and the version route switches between them. The reply is newline-delimited JSON: `user`, then `step`, `sources` and `draft` events, then `done` with the saved answer, or `error`. Empty lines keep the connection open. `sources` lists newly found pages in `found` (`url`, `title`) while the search goes on; they have no numbers, and the answer's final list is in `done`. With Ollama, `draft` carries the next piece of the unchecked answer in `text`; `reset: true` means it replaces the draft so far. The checked answer arrives complete in `done`, and it is saved even if the client disconnects.

`POST /webui/login` sets the cookie `crawllama_login`: the API key, encrypted, `HttpOnly` and `SameSite=Strict`. It replaces the `X-API-Key` header; changes still need the CSRF token and a valid origin. Revoking the key or changing `CRAWLLAMA_API_KEY` ends the sign-in. Browsers share cookies between all ports of a host, so do not use it where another port of the same host runs a service you do not trust.

### Local Documents

Text documents for the local document search. All users of the installation share them: everyone who may ask questions can get answers from them. All endpoints need the admin role.

| Endpoint | Purpose |
|---|---|
| `GET /documents` | List documents with `passages`, `characters` and `added` |
| `POST /documents` | Add a document: `{"name": "notes.md", "text": "..."}` |
| `POST /documents/text` | Convert a PDF or `.docx` file (up to 25 MB, sent as the request body) to text. Saves nothing: add the returned `text` with `POST /documents` |
| `DELETE /documents` | Delete a document: `{"name": "notes.md"}` |

A document with the same name replaces the earlier one. One request takes up to 40,000 characters within the 128 KiB request body limit. For longer text, send up to 100 parts in order using `part` (from 0) and `parts`. Include the `upload` ID from the first response with later parts. The same admin can resend an accepted part with identical text.

An unfinished upload is hidden from search and document lists. The old version stays searchable until the final part and replacement commit together. Only the admin who started the upload can cancel it using `DELETE` with `name` and `upload`. The upload API counts published and staged passages against a combined limit of 50,000. It allows eight unfinished uploads, which expire after one hour of inactivity.

The first document downloads the embedding model (about 83 MB) unless it is already on the computer.

### Memory Store

Persistent storage for OSINT findings. Categories (singular or plural): `email`, `phone`, `ip`, `username`, `domain`, `note`. A store holds up to 100 entries per category and user ID; entries written through the API share one user ID within the principal's store.

| Endpoint | Description |
|----------|-------------|
| `GET /memory` | All entries of all categories |
| `GET /memory/recall/{category}` | `count` and `results` of one category |
| `GET /memory/stats` | Entry counts and timestamps |
| `POST /memory/remember` | Store `{"category": "email", "value": "contact@example.com"}` |
| `DELETE /memory/forget` | Delete one value, a category or everything |

`/memory/forget` takes a JSON body:

| Body | Effect |
|------|--------|
| `{"category": "email", "value": "contact@example.com"}` | Delete one value |
| `{"category": "emails"}` | Clear the category |
| `{"category": "all"}` | Clear all memory |

Write operations return HTTP 200 with `"status": "failed"` when nothing changed, for example for a duplicate or an unknown value. Check `status`.

**Entry format** (`/memory/recall/emails`):
```json
{
  "status": "success",
  "category": "emails",
  "count": 1,
  "results": [
    {"value": "contact@example.com", "added_at": "2026-10-26T15:30:00", "user_id": "anonymous", "metadata": {}}
  ]
}
```

Notes store their content in `text` instead of `value`. Phone entries also keep the `original` spelling.

---

### Cache Management

- `GET /cache/stats` - File count, size, in-memory entries and cache directory.
- `POST /cache/clear` - Clear the response cache of all users. **Admin only.**

---

### Session Management

- `POST /session/save` - Save the current session.
- `POST /session/load` - Load the saved session.
- `POST /session/clear` - Clear history and saved results. Also clears the memory store if `memory.auto_clear_on_clear` is enabled.

A save or clear returns HTTP 409 if the saved session changes during the operation
or its write lock is busy. Check the latest session before retrying a clear.
Loading a missing or unreadable session also returns HTTP 409. Other write failures
return HTTP 500.

---

### Configuration

#### `GET /config` *(Admin only)*

Returns the active configuration in `data`. Secrets, including those inside lists, show as `***REDACTED***`, and credentials are removed from URLs.

#### `PATCH /config` *(Admin only, CSRF required)*

```bash
curl -X PATCH http://localhost:8000/config \
  -H "X-API-Key: your-admin-key" \
  -H "Content-Type: application/json" \
  -d '{"category": "llm", "key": "temperature", "value": 0.8}'
```

- Only existing keys can be changed, and the value must keep its type (otherwise `400`).
- Settings under `paths` and `plugins`, `logging.file` and `memory.file_path` can only be edited on the host (`403`).
- `409` means `config.json` failed to load at startup, is locked, or changed on the host.
- Restart the API for changes to take effect.

---

### Plugins & Tools

| Endpoint | Description |
|----------|-------------|
| `GET /plugins` | `available` (files on disk), `loaded`, `plugins` (details) and `count` |
| `POST /plugins/{name}/load` | Load a plugin that is enabled in `config.json` with a matching SHA-256. **Admin only** |
| `POST /plugins/{name}/unload` | Unload a plugin and the plugins that depend on it. **Admin only** |
| `POST /plugins/{name}/reload` | Re-read `config.json` (for example the new `sha256` after an update) and load again. `failed_dependents` lists dependents that could not be restored. **Admin only** |
| `GET /tools` | Names and `count` of the tools the lazy loader has loaded so far |

Plugin operations share a queue within each API process; the `loaded` list, plugin details and loaded count come from the same snapshot. A refused load returns `400`. See the [Plugin Tutorial](PLUGIN_TUTORIAL.md).

---

### OSINT

#### `POST /osint/query` - OSINT Query with Operators

```bash
curl -X POST http://localhost:8000/osint/query \
  -H "X-API-Key: your-key" \
  -H "Content-Type: application/json" \
  -d '{"query": "email:contact@example.com"}'
```

**Operators:** `email:`, `phone:` (or `phonenumber:`), `ip:`, `domain:`, `username:`, `site:`, `inurl:`, `intext:`, `intitle:`, `filetype:`, `country:`, `lang:`, `region:` and `-term` to exclude. Hourly compliance limits apply on top of the rate limits. See [OSINT Usage](../osint/OSINT_USAGE.md).

#### `POST /osint/company` - Company Intelligence

```bash
curl -X POST http://localhost:8000/osint/company \
  -H "X-API-Key: your-key" \
  -H "Content-Type: application/json" \
  -d '{"company_name": "Example GmbH", "country": "DE"}'
```

| Field | Format |
|-------|--------|
| `company_name` | Required, up to 200 characters |
| `country` | Two-letter code such as `DE` or `US` (a full name returns `422`) |
| `region` | `xx-xx`, such as `de-de` or `us-en` |
| `language` | Two-letter code such as `de` or `en` |

Both endpoints return `status`, `query`, `answer` and `elapsed_time`; `/osint/company` adds `company_name`.

#### `POST /osint/company/history` - Company History

Compares archived versions of a company website: `{"company_name": "Example Corp", "domain": "example.com", "from_year": 2015, "to_year": 2026}`. `GET /osint/company/history/coverage?company_name=...` lists the archived years. Fields and limits: [Company History](../osint/COMPANY_HISTORY.md).

---

### Security & Admin

#### `POST /csrf-token` - Get CSRF Token

Returns `csrf_token` and `expires_in` (3600 seconds). The token is bound to your API key. A new token replaces the previous one.

#### Role Management (RBAC)

- `POST /admin/roles/assign` - Assign `admin`, `user` or `read_only` to the principal of a key. **Admin only.**
  Body: `{"api_key_to_manage": "...", "role": "user"}`
- `DELETE /admin/roles/revoke` - Reset a key's principal to the default role. **Admin only.**
  Body: `{"api_key_to_revoke": "..."}`
- `GET /admin/roles/list` - All role assignments. **Admin only.**
- `GET /admin/roles/stats` - RBAC statistics. **Admin only.**
- `GET /admin/roles/me` - Your own role and permissions.

#### Audit Logs

- `GET /admin/audit/logs` - Query audit logs. **Admin only.** Filters: `event_type`, `user_id`, `status`, `limit` (default 100, max 1000).
- `GET /admin/audit/stats` - Audit log statistics. **Admin only.**

```bash
curl -H "X-API-Key: your-admin-key" \
  "http://localhost:8000/admin/audit/logs?event_type=authentication&limit=50"
```

#### API Key Management

- `POST /admin/api-keys/generate` - Generate a key. **Admin only.** Optional: `user_id` (default: yourself), `expiry_days` (default 90, max 365, `0` = no expiry).
- `POST /admin/api-keys/rotate` - Issue a replacement for your managed key. The old key stays active until you revoke it. The new key never outlives the old one's expiry date. The bootstrap key cannot be rotated here; change it in `.env`.
- `GET /admin/api-keys/list` - List your keys (metadata only, never the key values).
- `DELETE /admin/api-keys/revoke/{key_id}` - Revoke a key by ID (own keys only, unless admin).

A new key is shown once. Each principal can have 5 active keys; a further request returns `400`.

#### `GET /dev/api-key` - Development Key

Returns the auto-generated temporary API key. Only available in development mode from a loopback client; returns `404` otherwise.

---

## Error Handling

| Status | Meaning |
|--------|---------|
| `400` | Invalid input, category, setting or plugin |
| `401` | Missing or invalid API key |
| `403` | Insufficient role, missing CSRF token or `Origin`/`Referer`, or a setting that is locked for the API |
| `404` | Unknown key ID, or development endpoint disabled |
| `409` | Session or configuration conflict |
| `413` | Request body larger than 128 KiB |
| `422` | Validation error |
| `429` | Rate limit exceeded, or too many failed logins |
| `500` | Internal error |
| `503` | Component not initialized, or the Redis security store is unavailable |

Errors have the form `{"detail": "Invalid or missing API key"}`. For `422`, `detail` is a list of objects with `loc`, `msg` and `type`.

---

## Client Examples

### Python

```python
import requests

API_URL = "http://localhost:8000"
headers = {"X-API-Key": "your-key", "Origin": API_URL}

result = requests.post(
    f"{API_URL}/query",
    headers=headers,
    json={"query": "What is machine learning?"},
).json()
print(result["answer"], result["elapsed_time"])

# Write endpoints also need a CSRF token
token = requests.post(f"{API_URL}/csrf-token", headers=headers).json()["csrf_token"]
requests.post(
    f"{API_URL}/memory/remember",
    headers={**headers, "X-CSRF-Token": token},
    json={"category": "email", "value": "test@example.com"},
).raise_for_status()

emails = requests.get(f"{API_URL}/memory/recall/emails", headers=headers).json()
print(f"Found {emails['count']} emails")
```

### JavaScript/Node.js

```javascript
const axios = require('axios');

const API_URL = 'http://localhost:8000';
const headers = { 'X-API-Key': 'your-key', 'Origin': API_URL };

async function query() {
  const { data } = await axios.post(
    `${API_URL}/query`,
    { query: 'Compare Python vs JavaScript', use_multihop: true, max_hops: 3 },
    { headers },
  );
  console.log(data.answer, data.steps, data.confidence);
}

query();
```

---

## Environment Variables

| Variable | Default | Description |
|----------|---------|-------------|
| `CRAWLLAMA_API_KEY` | temporary key | Bootstrap admin key, at least 32 characters |
| `RATE_LIMIT_SECRET` | - | **Required outside development mode.** Keep it stable: changing it invalidates issued keys |
| `RATE_LIMIT` | `60` | Requests per minute and principal |
| `AUTH_FAILURE_LIMIT` | `20` | Failed logins per minute and IP address |
| `ALLOWED_ORIGINS` | localhost ports 3000 and 8000 | Comma-separated CORS origins; `*` is ignored |
| `ALLOWED_HOSTS` | `localhost,127.0.0.1` | Accepted `Host` values; `*` stops the startup |
| `CRAWLLAMA_NO_UI` | `false` | `true` serves only the REST API, like `--no-ui` |
| `CRAWLLAMA_HOST`, `CRAWLLAMA_PORT` | `127.0.0.1`, `8000` | Bind address; `HOST` and `PORT` are fallbacks |
| `CRAWLLAMA_DEV_MODE` | `false` | See [Development Mode](#development-mode) |
| `SECURITY_STRICT_MODE` | `false` | Refuse to start on security configuration issues |
| `REDIS_URL` | `redis://localhost:6379/0` | Shared rate limits, roles, CSRF tokens and keys; local fallback if Redis is unreachable at startup (not for managed keys once they have been moved to Redis) |
| `BRAVE_API_KEY`, `SERPER_API_KEY`, `SEARXNG_URL` | - | Optional search providers |

See [CONFIG_REFERENCE.md](CONFIG_REFERENCE.md) for all settings.

---

## Troubleshooting

| Problem | Check |
|---------|-------|
| API does not start | `RATE_LIMIT_SECRET` is set; example values for the key or secret were replaced; port 8000 is free; `config.json` is valid; Tor is reachable if Tor mode is on; see the log |
| `401` | `X-API-Key` header is set and the key has not expired |
| `403` | `Origin` header, CSRF token and role (`GET /admin/roles/me`) |
| `429` | Wait, or raise `RATE_LIMIT`. Per-endpoint Redis limits are fixed in `utils/redis_rate_limiter.py` |
| `503` | `GET /health` shows which component is unavailable; see the startup log |

Report problems through [GitHub Issues](https://github.com/arn-c0de/Crawllama/issues), vulnerabilities as described in [SECURITY.md](../../.github/SECURITY.md).
