# Security Policy

> **Status:** Current | **Version:** v1.4.12 | **Last Updated:** 2027-01-01 | **Last Reviewed:** 2027-01-01

**Navigation:** [README](../README.md) | [Contributing](CONTRIBUTING.md) | [Docs](../docs/README.md) | [Changelog](../CHANGELOG.md)

---

## Supported Versions

| Version | Security updates |
|---------|------------------|
| **1.4.12** | Yes |
| 1.4.11 and older | No |

## Reporting Vulnerabilities

**Do not open a public GitHub issue for a vulnerability.** That could put other users at risk. Report it through one of these channels:

- **GitHub Security Advisory (preferred):** open [Security Advisories](https://github.com/arn-c0de/Crawllama/security/advisories), click "Report a vulnerability" and fill out the form.
- **Email (alternative for sensitive leaks):** [arn-c0de@protonmail.com](mailto:arn-c0de@protonmail.com), subject `[SECURITY] Short Description`. Proton Mail offers end-to-end encryption.

Please include:

- Type of vulnerability (e.g. code injection, XSS, arbitrary file read)
- Affected version(s) and component (file or endpoint)
- Steps to reproduce, with proof-of-concept code or a screenshot
- Potential impact (e.g. remote code execution, data leak, denial of service)
- Suggested solution and CVE ID, if you have them

### Response Times

We aim for:

| Step | Target |
|------|--------|
| Initial response | 48 hours |
| First assessment | 7 days |
| Fix for critical issues | 30 days |
| Fix for moderate issues | 90 days |

### Severity Levels

Severity follows [CVSS v3.1](https://www.first.org/cvss/calculator/3.1):

| Severity | CVSS score | Examples |
|----------|------------|----------|
| **Critical** | 9.0–10.0 | Remote code execution, authentication bypass |
| **High** | 7.0–8.9 | SQL injection, XSS |
| **Medium** | 4.0–6.9 | CSRF, information disclosure |
| **Low** | 0.1–3.9 | Minor information leaks |

### Disclosure Policy

After a vulnerability is fixed:

1. A security advisory is published on GitHub.
2. A CVE is requested for high and critical issues.
3. The release notes mention the fix without details.
4. The reporter is credited, if desired.
5. Full disclosure follows after a 30-day waiting period.

There is no bug bounty program. Reporters are credited in the release notes and in the hall of fame, if desired.

**Hall of fame:** no reports yet.

## Known Security Risks

### Local Operation

CrawlLama is designed for **local operation**. Use an Ollama server on your machine with a locally running model to keep LLM processing on the machine. A remote Ollama server or a cloud model receives the prompts and context needed to answer. Web searches and page fetches always need internet access; use [Tor Mode](../docs/guides/TOR_MODE.md) (`TOR_MODE=1`), a VPN or a proxy for more privacy.

The API binds to `127.0.0.1` by default. If you expose it, follow [Production Deployment](#production-deployment).

### Web Scraping

Websites may contain harmful content, user-controlled URLs can be abused for server-side request forgery (SSRF), and redirects or large downloads can exhaust resources. Mitigations:

- SSRF validation with DNS-rebinding protection, repeated for every redirect (`utils/validators.py`, `utils/safe_fetch.py`). The address policy blocks standard IPv6 translation and tunnel ranges and applies the IPv4 rules to mapped IPv4 addresses.
- Domain blacklist (`data/blacklist.txt`)
- Timeouts, redirect limits and response size limits
- robots.txt is respected
- Search queries, text sent to external models, displayed source links and exported reports redact URL user information and recognized credential parameters. Links used for direct page retrieval can still contain the original access parameters.

### LLM-specific Risks

Search results can contain prompt injections, the RAG database can contain false information, and the model can hallucinate. Mitigations:

- Injection filtering and `[EXTERNAL_WEB_CONTENT_*]` trust markers around crawled pages. This reduces the risk but does not remove it: a hostile page can still influence the text of an answer (see finding 4 of the [security audit](../docs/SECURITY_AUDIT_2026-07-23.md)).
- Optional [hallucination detection](../docs/guides/HALLUCINATION_DETECTION.md), disabled by default for performance
- Source attribution

### Dependency Vulnerabilities

```bash
# Check dependencies for known vulnerabilities
pip-audit
safety check

# Check the lockfile and the installed packages
uv lock --check
uv run --no-sync python scripts/check_installed.py

# Check the review list against pyproject.toml (omit --check to refresh it)
python scripts/check_packages.py --check --output config/packages_to_check.txt
```

Dependabot creates pull requests for security updates.

**`orjson` replacement:** use `uv >= 0.9.8` and run `uv sync` with your usual extras to remove vulnerable
`orjson` installations (#168–#170). LangSmith and LangGraph SDK use `meteorjson` directly. ChromaDB still
requires `orjson` by name, so we use the
[compatibility extra](https://pypi.org/project/meteorjson/#migrating-from-orjson). `check_installed.py` runs
`uv pip check` and accepts that single missing requirement only after verifying that ChromaDB loads
`meteorjson` and that the upstream `orjson` distribution is absent. Revisit the replacement before
[Trail of Bits' maintenance commitment](https://blog.trailofbits.com/2026/12/10/unpatched-critical-vulnerabilities-in-orjson/)
ends on May 31, 2027.

## Security Features

The [API Security Hardening Guide](../docs/security/api-security-guide.md) describes the API features in detail, including endpoints and examples.

| Feature | Summary |
|---------|---------|
| Authentication | `X-API-Key` header; failed attempts are limited per IP (`AUTH_FAILURE_LIMIT`, default 20 per minute) |
| Roles (RBAC) | `admin` (everything), `user` (queries, memory, sessions), `read_only` (queries and read endpoints; default for new principals) |
| CSRF protection | Token from `POST /csrf-token` in the `X-CSRF-Token` header for the protected write endpoints, plus Origin/Referer validation |
| Rate limiting | `RATE_LIMIT` (default 60 requests per minute) per principal; stricter per-endpoint limits when Redis is available |
| Sessions and memory | Each API principal has its own conversation session and memory store |
| Audit log | `logs/audit.json`, owner-only, readable through `GET /admin/audit/logs` (admin) |
| API key rotation | Several active keys per user, expiry and revocation through `/admin/api-keys/*` |
| Security headers | Content-Security-Policy, `X-Content-Type-Options`, `X-Frame-Options: DENY`, `X-XSS-Protection`, `Referrer-Policy`, `Permissions-Policy`; `Strict-Transport-Security` over HTTPS |
| Startup validation | Strict mode requires separate API and rate-limit secrets of at least 32 characters, verified TLS for remote Redis, and development mode disabled |
| Input validation | `is_safe_url()`, `validate_url_ssrf_safe()`, `validate_query()` (importable from `utils/validators.py`) |
| Domain blacklist | `data/blacklist.txt`, one regular expression per line |
| Plugin verification | A plugin runs only if `config.json` lists it with `enabled: true` and a matching SHA-256; the hash is checked on the exact bytes executed, and plugin names are validated against path traversal |
| Encrypted keys | `SecureConfig().set_api_key("NAME", "secret", encrypt=True)` (`utils/secure_config.py`) stores a key encrypted in `.env`; without `encrypt=True` it is stored as plain text |

## Best Practices

### For Users

- Keep secrets in `.env` and never commit them. Use API keys with at least 32 characters.
- Keep the API local, or put it behind a reverse proxy with TLS.
- Give each API key the lowest role it needs, and rotate keys regularly.
- Install security updates promptly.

### For Developers

- Validate inputs and sanitize LLM output with the helpers above.
- Protect write endpoints with the guard sets in `api/dependencies.py` (`USER_WRITE`, `ADMIN_WRITE`, ...). They combine rate limit, `verify_csrf_token` and `verify_role(...)`.
- Log security-relevant actions with the audit logger (`core/audit_logger.py`).
- Write security tests (CSRF, RBAC, input validation) and have security-critical changes reviewed.
- Run `pip-audit` before every release.

### Production Deployment

```bash
# .env
CRAWLLAMA_API_KEY=                  # at least 32 characters
RATE_LIMIT_SECRET=                  # persistent secret; the API does not start without it
HMAC_KEY=                           # dedicated key for hashing personal data
ALLOWED_HOSTS=yourdomain.com,www.yourdomain.com
ALLOWED_ORIGINS=https://yourdomain.com,https://www.yourdomain.com
SECURITY_STRICT_MODE=true
REDIS_URL=redis://localhost:6379/0  # for distributed deployments
```

- Use HTTPS and expose only the necessary ports through a firewall or reverse proxy.
- Never enable `CRAWLLAMA_DEV_MODE`.
- Use Redis for shared rate limits, CSRF tokens, roles and API keys when several processes serve the API.
- Review `/admin/audit/logs` weekly and set up log aggregation.
- Store key backups securely and record who has which role.
- Have an incident plan, see [Secret Leak Response](../docs/security/SECRET_LEAK_RESPONSE.md), and subscribe to the security advisories.

## Security Checklist Before Release

- [ ] `pip-audit` shows no critical or high vulnerabilities
- [ ] No secrets in code or config (`uv run python scripts/secret_scanner.py`), and `.env.example` contains only placeholders
- [ ] Security tests pass (`uv run pytest tests/security/ -v`). They cover rate limiting (Redis and fallback), input validation, CSRF, RBAC and managed keys, the access level of every route (`test_route_authorization.py`), key storage, session isolation, file permissions, and headers on `403`/`429`
- [ ] New write endpoints have CSRF protection and a role check
- [ ] LLM output is shown as text or through the escaping Markdown renderer (`static/js/markdown.js`), never inserted as HTML
- [ ] Domain blacklist updated
- [ ] Startup validation passes with `SECURITY_STRICT_MODE=true`
- [ ] Production configuration reviewed (`ALLOWED_HOSTS`, `ALLOWED_ORIGINS`, `HMAC_KEY`, `RATE_LIMIT_SECRET`, Redis, TLS)
- [ ] Documentation updated (`SECURITY.md`, `docs/security/api-security-guide.md`, `docs/guides/API_USAGE.md`)

## Further Resources

- [OWASP Top 10](https://owasp.org/www-project-top-ten/)
- [CWE Top 25](https://cwe.mitre.org/top25/)
- [Responsible disclosure](https://en.wikipedia.org/wiki/Responsible_disclosure)
