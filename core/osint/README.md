# OSINT Module for CrawlLama

> **Status:** Current | **Version:** v1.4.12 | **Last Updated:** 2027-01-01 | **Last Reviewed:** 2027-01-01

Developer reference for `core/osint/`. Operators, credentials, limits and troubleshooting for users are in the [OSINT guide](../../docs/osint/OSINT_USAGE.md).

## Legal & Ethical Use Only

- **Permitted:** security research, threat intelligence, investigative journalism, compliance and due diligence, academic research, and legal investigations with proper authorization.
- **Prohibited:** stalking, harassment, identity theft, fraud, unauthorized surveillance, privacy violations and any illegal activity.
- Commercial use is possible if you comply with local law and the terms of the searched platforms.

Queries through the agent, the API and `OSINTTool` pass terms acceptance, rate limits and audit logging. **Direct calls to the classes below bypass these checks**, so call `OSINTCompliance` yourself.

## Module Structure

```
core/osint/
├── __init__.py           # Lazy exports
├── _common.py            # Shared helpers (Tor-guarded reverse DNS, provider URLs)
├── module.py             # IntelModule protocol and module registry
├── query_parser.py       # Operator parsing
├── email_intel.py        # Email analysis and breach lookup
├── email_vuln.py         # Email vulnerability check
├── phone_intel.py        # Phone analysis
├── ip_intel.py           # IP geolocation, network, cloud/VPN hints
├── domain_intel.py       # DNS records, hosting location, port 443 check
├── social_intel.py       # 12-platform username checks
├── social_platforms.py   # Platform definitions
├── linkedin_api_intel.py # Optional LinkedIn API client
├── archive_provider.py   # Archived website versions (Wayback Machine)
├── company_history.py    # Changes of a company website
├── company_intel.py      # Company reports from plain language
├── query_enhancer.py     # LLM query suggestions
├── compliance.py         # Terms, blocked terms, limits, audit log
├── formatting.py         # Report formatters
└── sources/              # Breach sources

tools/
├── osint_tool.py         # Unified Python interface
├── osint_formatting.py   # Its formatting helpers
├── osint_memory_ops.py   # Its memory operations
└── import_breaches.py    # Builds the local breach index (SQLite FTS5)
```

## Dependencies

| Command | Adds |
|---------|------|
| `uv sync` | Core features |
| `uv sync --extra osint` | `phonenumbers` (carrier, type, location), `dnspython` (MX, TXT, NS) and others |
| `uv sync --extra linkedin` | LinkedIn API client, Python 3.12 or later |

`uv sync` removes extras that are not named, so list all you need in one command.

## Python API

The email, phone, IP, domain, social and company classes share two methods (`IntelModule` in `module.py`): `analyze(target)` returns the result dictionary and `format(result)` the report text. `analyze` is synchronous in every class, also where the specific method (`lookup_ip`, `analyze_username`) is asynchronous. The specific methods shown below remain.

### Operators

```python
from core.osint import OSINTQueryParser

query = OSINTQueryParser().parse("site:github.com inurl:python filetype:md")
print(query.site, query.inurl, query.filetype)  # github.com python md
```

### Email

```python
from core.osint import EmailIntelligence

result = EmailIntelligence().analyze_email("john.doe@company.com", include_breaches=False)
print(result["valid"], result["domain"], result["mx_records"], result["disposable"])
print(result["variations"])   # john.doe, johndoe, john_doe, ... @company.com
print(result["confidence"])   # 0.0-1.0
```

`include_breaches` defaults to `True` and then sends the address to the active breach sources; the result is in `breach_info`. `BreachManager` and `create_default_manager(config)` in `core.osint.sources` give direct access to the sources.

### Phone

```python
from core.osint import PhoneIntelligence

result = PhoneIntelligence().analyze_phone("+49 151 12345678")
print(result["valid"], result["formatted"], result["type"], result["carrier"])
```

All fields: [Phone Intelligence](../../docs/osint/PHONE_INTELLIGENCE.md#api-reference).

### IP and domain

```python
import asyncio
from core.osint import DomainIntelligence, IPIntelligence

async def main():
    async with IPIntelligence() as intel:
        result = await intel.lookup_ip("8.8.8.8")
        print(result["type"], result["geolocation"].get("country"))
        print(intel.format_results(result))

asyncio.run(main())

domain = DomainIntelligence()
print(domain.format_results(domain.analyze_domain("example.com")))
```

### Social and company

```python
import asyncio
from core.osint import CompanyIntelligence, SocialIntelligence

social = SocialIntelligence()
result = asyncio.run(social.analyze_username("john_doe", platforms=["github", "reddit"]))
print(social.generate_social_report(result))

company = CompanyIntelligence()
print(company.format_report(company.analyze_company("Analyze company Siemens AG")))
```

Details: [Social Intelligence](../../docs/osint/SOCIAL_INTELLIGENCE.md), [Company Intelligence](../../docs/osint/COMPANY_INTELLIGENCE.md).

### Query suggestions

`QueryEnhancer` works with any client that has a `generate` method.

```python
from core.llm_client import OllamaClient
from core.osint import QueryEnhancer

enhancer = QueryEnhancer(OllamaClient())
enhancer.generate_variations("security researcher", max_variations=5)
enhancer.suggest_operators("find Example Corp on LinkedIn")  # e.g. {"site": "linkedin.com"}
enhancer.identify_entity_type("test@example.com")            # "email"
```

### Compliance

```python
from core.osint import OSINTCompliance

compliance = OSINTCompliance()  # log_dir="data/osint_logs", config=None
if not compliance.check_terms_accepted("user123"):
    print(compliance.display_terms())
    compliance.accept_terms("user123")  # only after the user agreed

allowed, reason = compliance.check_query("email:test@example.com", "user123", "email_search")
stats = compliance.get_usage_stats("user123")
print(allowed, reason, stats["total_requests_last_hour"], stats["remaining_limits"])
```

`query_type` also accepts a list; the quotas are then consumed together or not at all.

### OSINTTool

`OSINTTool` combines the classes for library use. The CLI and API agents do not use it.

```python
from core.llm_client import OllamaClient
from tools.osint_tool import OSINTTool

osint = OSINTTool(OllamaClient(), config={})
if not osint.check_terms():
    osint.accept_terms()

result = osint.process_query("email:test@example.com")
print(result["query_type"], result["intelligence"], result["suggestions"])
```

Unlike the agent, it also recognizes bare IP addresses and `@handle`, and processes comma-separated emails and phone numbers in batches. Only this class reads `osint.enabled` (default `true`).

## Audit Logs and Stored Data

Files in `data/osint_logs/`:

| File | Content |
|------|---------|
| `osint_queries_YYYY-MM.jsonl` | Approved queries |
| `breach_queries_YYYY-MM.jsonl` | Source, hashed email, result count, success |
| `violations.jsonl` | Blocked queries |
| `terms_accepted.json` | Terms acceptance per user |
| `rate_limits.sqlite3` | Sliding-window quotas, shared between processes |

```json
{"timestamp": "2027-01-01T10:30:00", "user_id": "user123", "query_hash": "5994471a...", "query_type": "email_search", "status": "approved"}
```

- Hashes are keyed (HMAC-SHA256), and logs do not contain the query text. They are not encrypted.
- Agent lookups also store data in the memory and session files, see [stored data](../../docs/osint/OSINT_USAGE.md#compliance--limits). Consider this for GDPR retention and deletion duties.
- Reports exported with `/export-report md|txt` are encrypted with the local key file `.encryption_key`.

## Testing

```bash
uv run pytest tests/osint/ -v
```

## Planned

- Social graph visualization, real-time monitoring and fake account detection

## Resources

- [OSINT Framework](https://osintframework.com/), [OSINT Techniques](https://inteltechniques.com/), [Ethical OSINT Guide](https://www.osintme.com/), [GDPR](https://gdpr.eu/)
- [Issues](https://github.com/arn-c0de/Crawllama/issues), [crawllama.support@protonmail.com](mailto:crawllama.support@protonmail.com)
