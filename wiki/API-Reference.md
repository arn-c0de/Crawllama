# API Reference

> **Status:** Current | **Version:** v1.4.12 | **Last Updated:** 2027-01-01 | **Last Reviewed:** 2027-01-01

Start the server with `./run_api.sh` (Windows: `run_api.bat`). It listens on `http://localhost:8000`; interactive documentation is at `/docs`. Request and response details with examples are in the [API Usage Guide](https://github.com/arn-c0de/Crawllama/blob/main/docs/guides/API_USAGE.md).

## Authentication

Set these values in `.env`:

```bash
CRAWLLAMA_API_KEY=your_secure_api_key      # at least 32 characters; this key gets the admin role
RATE_LIMIT_SECRET=your_persistent_secret   # required outside development mode
```

| Header | Needed for |
|--------|------------|
| `X-API-Key` | All endpoints except `/`, `/api`, `/health`, `/docs`, `/redoc` and `/dev/api-key` |
| `Origin` or `Referer` | Every `POST`, `PATCH` and `DELETE` request except `/csrf-token`. Use the API's own address or one from `ALLOWED_ORIGINS` |
| `X-CSRF-Token` | Endpoints marked CSRF below; get the token from `POST /csrf-token` |

```bash
curl -X POST http://localhost:8000/query \
  -H "X-API-Key: your_secure_api_key" \
  -H "Origin: http://localhost:8000" \
  -H "Content-Type: application/json" \
  -d '{"query": "What is Python?"}'
```

Roles are `admin`, `user` and `read_only` (default for keys without an assigned role). Each user has an isolated session and memory store.

For local testing, `CRAWLLAMA_DEV_MODE=true` disables these checks for direct loopback requests only. Never use it in production.

## Query

| Endpoint | Body |
|----------|------|
| `POST /query` | `query`; optional `use_tools` (default `true`), `use_multihop` (default `false`), `max_hops` (1-5, default 3) |
| `POST /query-adaptive` | `query`; optional `use_tools`, `force_complexity` (`low`, `mid`, `high`), `enable_escalation` (default `true`) |
| `POST /osint/query` | `query` with operators such as `email:test@example.com`, `ip:8.8.8.8`, `phone:+123456789`, `domain:` or `username:` |
| `POST /osint/company` | `company_name`; optional `country` (`DE`), `region` (`de-de`), `language` (`de`) |
| `POST /osint/company/history` | `company_name`; optional `domain`, `from_year`, `to_year` |

Queries can have up to 5000 characters.

## Memory

Categories: `email`, `phone`, `ip`, `username`, `domain`, `note` (plural forms work too).

| Endpoint | Description | Access |
|----------|-------------|--------|
| `GET /memory` | All entries | any key |
| `GET /memory/recall/{category}` | Entries of one category | any key |
| `GET /memory/stats` | Entry counts | any key |
| `POST /memory/remember` | `{"category": "email", "value": "target@example.com"}` | user + CSRF |
| `DELETE /memory/forget` | `category` and optional `value`; category `all` deletes everything | user + CSRF |

## Session and Cache

| Endpoint | Description | Access |
|----------|-------------|--------|
| `POST /session/save`, `/session/load`, `/session/clear` | Save, load or clear your own session | user + CSRF |
| `GET /cache/stats` | Cache statistics | any key |
| `POST /cache/clear` | Clear the cache of all users | admin + CSRF |

## System

| Endpoint | Description | Access |
|----------|-------------|--------|
| `GET /` | Web interface | open |
| `GET /api` | Name, version and documentation links | open |
| `GET /health` | Status of agent, multi-hop agent, memory store, system monitor and performance tracker | open |
| `GET /stats` | Agent, resource and performance statistics, uptime | any key |
| `GET /context/status` | Token limit, model and encoding | any key |
| `GET /security-info` | Limits, roles and enabled security features | any key |
| `GET /config` | Configuration with secrets redacted | admin |
| `PATCH /config` | Change one setting: `{"category": "llm", "key": "temperature", "value": 0.8}`. Needs a restart to take effect; file paths and plugins can only be changed on the host | admin + CSRF |

## Plugins and Tools

| Endpoint | Description | Access |
|----------|-------------|--------|
| `GET /plugins` | Available and loaded plugins | any key |
| `POST /plugins/{name}/load`, `/unload`, `/reload` | Load, unload or reload an allowlisted plugin with a matching SHA-256 | admin + CSRF |
| `GET /tools` | Loaded tools | any key |

## Security and Administration

| Endpoint | Description | Access |
|----------|-------------|--------|
| `POST /csrf-token` | CSRF token, bound to your key, valid for 1 hour | any key |
| `POST /admin/roles/assign` | `{"api_key_to_manage": "...", "role": "user"}` | admin + CSRF |
| `DELETE /admin/roles/revoke` | `{"api_key_to_revoke": "..."}`; resets to the default role | admin + CSRF |
| `GET /admin/roles/list`, `/admin/roles/stats` | Assignments and statistics | admin |
| `GET /admin/roles/me` | Your own role | any key |
| `GET /admin/audit/logs` | Filters: `event_type`, `user_id`, `status`, `limit` (max 1000) | admin |
| `GET /admin/audit/stats` | Audit statistics | admin |
| `POST /admin/api-keys/generate` | Optional `user_id`, `expiry_days` (default 90, 0 = no expiry) | admin + CSRF |
| `POST /admin/api-keys/rotate` | New key for yourself; the old one stays active until revoked | any managed key + CSRF |
| `GET /admin/api-keys/list` | Your keys (metadata only) | any key |
| `DELETE /admin/api-keys/revoke/{key_id}` | Revoke your own key; admins can revoke any | any key + CSRF |
| `GET /dev/api-key` | Auto-generated temporary key | development mode, loopback only |

## Error Handling

| Status | Meaning |
|--------|---------|
| `400` | Invalid input |
| `401` | Missing or invalid API key |
| `403` | Missing role, CSRF token or `Origin`/`Referer` |
| `404` | Unknown key ID or disabled endpoint |
| `409` | Session or configuration conflict |
| `413` | Request body larger than 128 KiB |
| `422` | Validation error |
| `429` | Rate limit exceeded (default 60 requests per minute) |
| `500` | Internal server error |
| `503` | Component or security store unavailable |

---
[Back to Home](Home.md)
