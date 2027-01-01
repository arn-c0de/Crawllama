# CodeQL Security Alerts - False Positives Guide

This document explains CodeQL alerts that were reviewed as **false positives**. Check an alert against the reasons below before dismissing it; the reasons apply only to the listed cases, and new code can contain real problems.

| Alert type | Dismissal reason |
|------------|------------------|
| Clear-text logging of URLs, queries and domains | "False positive - data is already sanitized" |
| #695 and #698 | "False positive - value passes through an unmodelled sanitizer (HMAC hashing / coordinate redaction)" |
| Incomplete URL substring sanitization in tests | "False positive - test assertion, not URL validation" |

## Clear-text Logging of Sensitive Information

CodeQL flags log calls with variables named `url`, `query` or `domain`, because such values could contain API keys or passwords.

**Affected files:** `tools/page_reader.py`, `core/agent/`, `utils/domain_blacklist.py`, `core/osint/domain_intel.py`, `utils/safe_fetch.py`, `core/memory/`, `app.py` and `api/`.

**Why these are false positives:**

- **URLs** are left out of the log message or pass through `sanitize_url_for_logging()` (`utils/sanitize.py`). It replaces credentials and sensitive query values: `https://api.com?key=secret` becomes `https://api.com?key=***REDACTED***`. Exception messages pass through `sanitize_exception_message()`.
- **Domains, IPs and usernames** pass through `sanitize_for_logging()` in the agent's OSINT flows; email addresses and phone numbers are logged as keyed hashes (`pii_log_id()`).

**Not covered:** some messages still contain the raw domain, IP or URL, mostly at debug level (`utils/rate_limiter.py`, `core/osint/domain_intel.py`, `core/osint/_common.py`, `core/osint/social_intel.py`). Do not dismiss alerts for these with the reason above.

### Alert #695 — `core/audit_logger.py` (`py/clear-text-logging-sensitive-data`)

CodeQL traces the raw `api_key` from the API layer (now `api/middleware.py`) through `AuditLogger.log_event()` and `AuditEvent.to_json()` to `self.logger.info(...)` and reports clear-text password logging.

**Why it is a false positive:** the API key is never logged in clear text. It is turned into a **keyed HMAC-SHA3-256 digest** (`hmac_sha256_hex(key, key=RATE_LIMIT_SECRET)`, see `utils/secure_hash.py`), which is irreversible, and then truncated by `_short_id()`. Only this identifier reaches the log. CodeQL does not recognize `hmac_sha256_hex` as a sanitizer. In addition, `AuditEvent.to_dict()` runs `_redact_sensitive()` over `error` and `metadata`, and the audit directory and file are restricted to `0700`/`0600`.

## Clear-text Storage of Sensitive Information

### Alert #698 — `core/report_exporter.py` (`py/clear-text-storage-sensitive-data`)

CodeQL traces geolocation coordinates from `core/osint/ip_intel.py` into the exported report and reports clear-text storage of location data.

**Why it is a false positive:** the exact coordinates are never written. `redact_coordinates()` (`utils/privacy.py`) reduces them to 2 decimal places (about 1.1 km) before they enter the report. CodeQL does not recognize it as a sanitizer. Reports are also Fernet-encrypted before they are written, and the export directory and files are restricted to `0700`/`0600`.

## Incomplete URL Substring Sanitization

CodeQL flags checks for one URL inside another string, because crafted URLs can bypass them. The affected code in `tests/integration/test_web_search.py`, `tests/osint/test_domain_intel.py` and `tests/unit/test_domain_blacklist.py` contains **test assertions**, not security checks:

```python
# Checking if URL appears in formatted output
assert "https://test.example.com" in formatted
```

## Preventing False Positives

- Two CodeQL configurations exclude test files: `.github/codeql/codeql-config.yml`, which no workflow in this repository references, and `config/codeql-config.yml`, which `scripts/run-codeql.sh` uses for local scans.
- Sanitize URLs with `sanitize_url_for_logging()` and never log API keys or other secrets directly.
