# API Security Hardening Guide

> **Status:** Current | **Version:** v1.4.12 | **Last Updated:** 2026-12-04 | **Last Reviewed:** 2026-12-04

**Origin:** Issue #13 — API Security Improvements (`app.py`, `api/middleware.py`, `api/dependencies.py`, `api/security_config.py`, `api/routers/`)

---

## Overview

CrawlLama's FastAPI layer includes multi-layer security controls enforced across `api/middleware.py`, `api/dependencies.py`, `api/security_config.py`, `api/sessions.py`, and `core/` security managers. Middleware ordering ensures that `429` rate-limit and CSRF `403` responses are audited and still carry security and CORS headers.

---

## Security Enhancements Implemented

### 1. CSRF Protection 

**Files Created:**
- `core/csrf_manager.py` - CSRF token management with Redis support
- `tests/security/test_csrf_protection.py` - Comprehensive CSRF tests

**Features:**
- Token generation with 1-hour expiration
- Double-submit cookie pattern
- Origin and Referer header validation
- Redis-backed distributed storage
- Automatic token cleanup

**API Endpoints:**
```bash
# Generate CSRF token
POST /csrf-token
Headers: X-API-Key: your-key
Response: {"csrf_token": "...", "expires_in": 3600}

# Use token in protected requests
POST /cache/clear
Headers:
 X-API-Key: your-key
 X-CSRF-Token: token-from-above
```

**Protected Endpoints:**
- Plugin management (`/plugins/*`)
- Cache operations (`/cache/clear`)
- Session operations (`/session/*`)
- Config updates (`PATCH /config`)
- Memory operations (`/memory/remember`, `/memory/forget`)

---

### 2. Role-Based Access Control (RBAC) 

**Files Created:**
- `core/rbac_manager.py` - Role management with Redis support
- `tests/security/test_rbac.py` - RBAC test suite

**Roles:**
- `admin` — Full access to all endpoints (`GET /config`, `PATCH /config`, `/plugins/{name}/load|unload`, `/admin/roles/*`, `/admin/audit/*`, `/admin/api-keys/generate`)
- `user` — Standard access including queries and write endpoints (`/memory/remember`, `/memory/forget`, `/cache/clear`, `/session/save|load|clear`)
- `read_only` — Read-only access (queries and read endpoints only)

Managed API keys generated via `/admin/api-keys/generate` act on behalf of the principal (`user_id`) they were issued to — roles, key listing, and revocation follow the owner.

**API Endpoints:**
```bash
# Get your role
GET /admin/roles/me
Headers: X-API-Key: your-key

# Assign role (admin only)
POST /admin/roles/assign
Headers: X-API-Key: admin-key, X-CSRF-Token: token
Body: {"api_key_to_manage": "user-api-key", "role": "user"}

# List all roles (admin only)
GET /admin/roles/list
Headers: X-API-Key: admin-key

# Get RBAC stats (admin only)
GET /admin/roles/stats
Headers: X-API-Key: admin-key

# Revoke role (admin only)
DELETE /admin/roles/revoke
Headers: X-API-Key: admin-key, X-CSRF-Token: token
Body: {"api_key_to_revoke": "user-api-key"}
```

**Role Hierarchy:**
- `admin >= user >= read_only`
- Higher roles inherit lower role permissions

When Redis holds roles or CSRF tokens, an outage returns HTTP 503 for
operations that require that store. Deployments initialized in memory mode
keep their roles and tokens local to each process.

---

### 3. Per-Principal Session Management

> **Note:** An earlier standalone `core/session_manager.py` (and no-op `POST /session/refresh`) was never wired into a live entry point and has been removed.

Since v1.4.12, every authenticated API principal gets its own isolated conversation session (`api/sessions.py`) covering conversation history, search results, and loaded pages. Clients cannot view or continue another principal's results, and follow-up answers are not shared across principals through the response cache.

Session state endpoints (requiring `user` role + CSRF token outside `DEV_MODE`):

```bash
POST /session/save   # Persist current session state
POST /session/load   # Reload persisted session state
POST /session/clear  # Reset conversation history
```

---

### 4. Comprehensive Audit Logging 

**Files:**
- `core/audit_logger.py` — Structured JSON audit logging (`_SecureRotatingFileHandler` re-applies `0o600` on every rotation; searches return newest events first)
- `api/middleware.py` — Audit, CSRF origin, and security-header middleware

**Features:**
- Structured JSON log format
- Automatic log rotation (10MB per file, 10 backups)
- Event types: authentication, authorization, api_request, security, configuration, data_access
- Search and filter capabilities
- Compliance-ready format

**Log Format:**
```json
{
 "event_id": "unique-id",
 "timestamp": "2026-02-10T12:00:00",
 "event_type": "authentication",
 "action": "api_key_verify",
 "user_id": "user_hash...",
 "status": "success",
 "ip_address": "192.168.1.1",
 "endpoint": "/query",
 "method": "POST",
 "status_code": 200,
 "response_time": 0.123,
 "metadata": {}
}
```

**API Endpoints:**
```bash
# Query audit logs (admin only)
GET /admin/audit/logs?event_type=authentication&status=failure&limit=100
Headers: X-API-Key: admin-key

# Get audit stats (admin only)
GET /admin/audit/stats
Headers: X-API-Key: admin-key
```

**Location:** `logs/audit.json` (rotates automatically)

---

### 5. API Key Rotation 

**Files Created:**
- `core/api_key_manager.py` - Key lifecycle management

**Features:**
- Multiple active keys per user (max 5)
- Graceful rotation (old key stays active)
- Key expiration (90 days default)
- Last used tracking
- Redis-backed distributed storage

When managed keys first move to Redis, CrawlLama imports existing file-backed
records and preserves revocations from either store. Keep the
`api_keys.json.redis` marker beside the key file on the same persistent volume.
After migration, managed-key authentication and administration require Redis.
The original file remains available for backup.

**API Endpoints:**
```bash
# Generate new API key (admin only)
POST /admin/api-keys/generate
Headers: X-API-Key: admin-key, X-CSRF-Token: token
Body: {"user_id": "optional", "expiry_days": 90}
Response: {"api_key": "NEW-KEY-SAVE-THIS", "key_id": "..."}

# Rotate your current key
POST /admin/api-keys/rotate
Headers: X-API-Key: current-key, X-CSRF-Token: token
Response: {"new_api_key": "NEW-KEY-SAVE-THIS", "note": "Old key still active"}

# List your keys (metadata only)
GET /admin/api-keys/list
Headers: X-API-Key: your-key

# Revoke a key
DELETE /admin/api-keys/revoke/{key_id}
Headers: X-API-Key: your-key, X-CSRF-Token: token
```

**Rotation Workflow:**
1. Generate new key via `/admin/api-keys/rotate`
2. Update applications to use new key
3. Verify new key works
4. Revoke old key via `/admin/api-keys/revoke/{key_id}`

---

### 6. Security Configuration Hardening 

**Changes Made:**

**Strengthened CSP Header:**
```
Content-Security-Policy:
 default-src 'self';
 script-src 'self'; # Removed 'unsafe-inline'
 object-src 'none';
 base-uri 'self';
 form-action 'self';
 frame-ancestors 'none';
 upgrade-insecure-requests;
```

**CORS Header Whitelist:**
- Changed from `allow_headers=["*"]` to whitelist:
- `["Content-Type", "Authorization", "X-API-Key", "X-CSRF-Token", "X-Requested-With"]`

**Startup Security Validation:**
- Validates API key strength (min 32 chars)
- Checks ALLOWED_HOSTS configuration
- Checks ALLOWED_ORIGINS configuration
- Warns about insecure settings
- Optional strict mode (`SECURITY_STRICT_MODE=true`)

**Environment Variables Validated / Used:**
```bash
CRAWLLAMA_API_KEY     # Required outside DEV_MODE, min 32 chars
ALLOWED_HOSTS         # Required for production
ALLOWED_ORIGINS       # Required for production (wildcard "*" rejected when allow_credentials=True)
RATE_LIMIT_SECRET     # Required outside DEV_MODE for HMAC key/rate-limit hashing
HMAC_KEY              # Optional dedicated HMAC key for utils/secure_hash.py (falls back to .encryption_key)
REDIS_URL             # Recommended for distributed state (atomic WATCH/MULTI token bucket)
SECURITY_STRICT_MODE  # Optional (true/false — fail closed on insecure startup config)
```

---

## Test Coverage

All security features are verified by the `tests/security/` suite (18 test modules):

| Feature | Test File(s) | Status |
|---------|--------------|--------|
| CSRF Protection | `tests/security/test_csrf_protection.py` | Complete |
| RBAC & Managed Key Principal | `tests/security/test_rbac.py`, `test_managed_key_principal.py` | Complete |
| Per-Principal Sessions | `tests/security/test_principal_sessions.py` | Complete |
| Middleware Order & Headers | `tests/security/test_middleware_order.py`, `test_security_headers.py` | Complete |
| Rate Limiting (App & Redis) | `tests/security/test_app_rate_limiting.py`, `test_redis_rate_limiting.py` | Complete |
| API Key Hashing | `tests/security/test_api_key_hashing.py` | Complete |
| SSRF & Redirect Validation | `tests/security/test_ssrf_protection.py`, `test_redirect_validation.py` | Complete |
| XSS, Sanitization & Path Traversal | `tests/security/test_xss_protection.py`, `test_query_input_sanitization.py`, `test_path_traversal.py` | Complete |
| Prompt Injection | `tests/security/test_prompt_injection.py`, `test_prompt_injection_bypass.py` | Complete |
| Memory Exhaustion & Quotas | `tests/security/test_memory_exhaustion.py`, `test_memory_store_limits.py` | Complete |

**Run Tests:**
```bash
# Run all security tests
uv run pytest tests/security/ -v

# Run specific feature tests
uv run pytest tests/security/test_csrf_protection.py tests/security/test_rbac.py -v
```

---

## Configuration Guide

### Minimal Production Configuration

```bash
# .env
CRAWLLAMA_API_KEY=your-strong-api-key-minimum-32-characters-long
ALLOWED_HOSTS=yourdomain.com,www.yourdomain.com
ALLOWED_ORIGINS=https://yourdomain.com,https://www.yourdomain.com
RATE_LIMIT_SECRET=your-secret-for-hmac-rate-limiting-minimum-32-chars
RATE_LIMIT=60 # Requests per minute
```

### Recommended Production Configuration

```bash
# .env
CRAWLLAMA_API_KEY=your-strong-api-key-minimum-32-characters-long
ALLOWED_HOSTS=yourdomain.com,www.yourdomain.com
ALLOWED_ORIGINS=https://yourdomain.com,https://www.yourdomain.com
RATE_LIMIT_SECRET=your-secret-for-hmac-rate-limiting-minimum-32-chars
RATE_LIMIT=60
REDIS_URL=redis://localhost:6379/0
SECURITY_STRICT_MODE=true
CRAWLLAMA_DEV_MODE=false
```

### Development Configuration

```bash
# .env
CRAWLLAMA_DEV_MODE=true # Disables auth/CSRF for testing
```

---

## Usage Examples

### 1. Basic Authentication

```bash
# Set API key
export API_KEY="your-api-key"

# Make authenticated request
curl -X GET http://localhost:8000/api \
 -H "X-API-Key: $API_KEY"
```

### 2. CSRF-Protected Request

```bash
# Step 1: Get CSRF token
CSRF_TOKEN=$(curl -X POST http://localhost:8000/csrf-token \
 -H "X-API-Key: $API_KEY" | jq -r '.csrf_token')

# Step 2: Use token in protected request
curl -X POST http://localhost:8000/cache/clear \
 -H "X-API-Key: $API_KEY" \
 -H "X-CSRF-Token: $CSRF_TOKEN" \
 -H "Origin: http://localhost:3000"
```

### 3. Check Your Role

```bash
curl -X GET http://localhost:8000/admin/roles/me \
 -H "X-API-Key: $API_KEY"
```

### 4. Rotate API Key

```bash
# Get CSRF token first
CSRF_TOKEN=$(curl -X POST http://localhost:8000/csrf-token \
 -H "X-API-Key: $API_KEY" | jq -r '.csrf_token')

# Rotate key
NEW_KEY=$(curl -X POST http://localhost:8000/admin/api-keys/rotate \
 -H "X-API-Key: $API_KEY" \
 -H "X-CSRF-Token: $CSRF_TOKEN" | jq -r '.new_api_key')

echo "New API key: $NEW_KEY"
echo "Save this key - it won't be shown again!"
```

### 5. Query Audit Logs (Admin Only)

```bash
# Get failed authentication attempts
curl -X GET "http://localhost:8000/admin/audit/logs?event_type=authentication&status=failure&limit=50" \
 -H "X-API-Key: $ADMIN_KEY"
```

---

## Security Improvements Summary

| Category | Before | Current (v1.4.12) |
|----------|--------|-------------------|
| CSRF Protection | None | Token + Origin/Referer middleware validation |
| Authorization | Flat (API key) | Role-based (3 levels: `admin`, `user`, `read_only`) + principal-bound managed keys |
| Audit Logging | Basic request logs | Structured JSON audit trail (`0o600` across rotations) |
| API Key Management | Static | Dynamic rotation (`0o600` key store) & per-IP auth failure throttling |
| Session Management | Shared global session | Per-principal isolated sessions (`api/sessions.py`) |
| Rate Limiting | Local only | Atomic Redis token bucket (`WATCH`/`MULTI`) with in-memory fallback |
| Security Headers | Good | Strengthened CSP, CORS wildcard guard, preserved on `403`/`429` |
| Configuration | Manual | Validated on startup + loopback-enforced `DEV_MODE` |

---

## Related Documentation

- [`SECURITY.md`](../../SECURITY.md) — Security policy and vulnerability reporting
- [`docs/guides/API_USAGE.md`](../guides/API_USAGE.md) — Full REST API reference
- [`docs/SECURITY_AUDIT_2026-07-23.md`](../SECURITY_AUDIT_2026-07-23.md) — Multi-domain static security audit report
- [`docs/security/SECRET_LEAK_RESPONSE.md`](SECRET_LEAK_RESPONSE.md) — Secret leak incident runbook
