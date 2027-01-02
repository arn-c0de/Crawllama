# OSINT Features - Quick Guide

> **Status:** Current | **Version:** v1.4.12 | **Last Updated:** 2027-01-01 | **Last Reviewed:** 2027-01-01

**Navigation:** [Home](../../README.md) | [Docs](../README.md) | [Quickstart](../getting-started/QUICKSTART.md) | [Context Usage](OSINT_CONTEXT_USAGE.md) | [Phone](PHONE_INTELLIGENCE.md) | [Social](SOCIAL_INTELLIGENCE.md) | [Company](COMPANY_INTELLIGENCE.md) | [Python API](../../core/osint/README.md)

This is the user guide: operators, lookups, limits and troubleshooting. Python classes and the log format are in the [module README](../../core/osint/README.md).

## Legal use

Use OSINT features only for lawful purposes such as security research, journalism, due diligence or authorized investigations. Stalking, harassment, identity theft and unauthorized surveillance are prohibited. The agent refuses requests for a private person's home address, residence or private phone number. All OSINT queries are logged as keyed hashes.

## Quick Start

```bash
uv sync --extra osint    # adds phonenumbers, dnspython and others; without it, phone and DNS checks are reduced
./run.sh                 # or: uv run python main.py
```

Type `accept` when the OSINT terms appear at the first interactive start. If you decline, normal search still works.

```bash
email:john.doe@company.com         # syntax, domain, breach sources, social platforms
phone:"+49 151 12345678"           # validation, location, carrier, web search
ip:8.8.8.8                         # geolocation, network, reverse DNS, VPN/cloud hints
domain:example.com                 # DNS records, hosting location, port 443 check
username:octocat                   # 12 social platforms
analyse company Acme Corp          # company report, no operator needed
company-history:"Acme Corp" from:2015  # website changes from archived versions
archive-coverage:example.com       # years with archived versions
site:github.com python             # advanced search
```

## Search Operators

Operators are case-insensitive and must start a word. Quote values that contain spaces.

| Operator | Purpose | Example |
|----------|---------|---------|
| `site:` | Search one domain | `site:github.com python` |
| `inurl:` | Text in the URL | `inurl:profile "software engineer"` |
| `intext:` | Text in the page | `intext:"contact email"` |
| `intitle:` | Text in the title | `intitle:"about us"` |
| `filetype:` | File type | `site:example.com filetype:pdf` |
| `email:` | Email lookup | `email:test@example.com` |
| `phone:` / `phonenumber:` | Phone lookup | `phone:"+49 30 12345678"` |
| `ip:` | IPv4 or IPv6 lookup | `ip:2001:4860:4860::8888` |
| `domain:` | Domain lookup | `domain:example.com` |
| `username:` | Social platform scan | `username:octocat` |
| `country:` / `lang:` / `region:` | Search region and language; only modify another query | `site:example.com country:de` |
| `-` | Exclude a term | `site:github.com python -java` |

- A bare IP address, a bare `@handle` or a single word does **not** start a lookup in the CLI or API. Use `ip:` or `username:`.
- `OR` is passed unchanged to the search engine: `site:linkedin.com OR site:xing.de developer`.
- `email:` and `phone:` accept comma-separated values, but the agent analyzes only the first one.
- An entity operator combined with `site:`, `inurl:` and similar runs the lookup and then a separate web search. That search does not include the username, IP address or domain value: `ip:1.1.1.1 site:cloudflare.com` searches only `site:cloudflare.com`.

Results are numbered. Use `source 1` or `quelle 1-3` to analyze them, see [OSINT results as context](OSINT_CONTEXT_USAGE.md).

## Lookup Types

### Email

The report shows validity, domain, username, disposable-provider status, whether the domain exists, a confidence value, breach status and matches of the name part on social platforms. It does not search the web for the address unless you add a search operator, for example `email:dev@example.com site:github.com`.

Breach status is `CLEAN`, `COMPROMISED` or `UNKNOWN`. `UNKNOWN` means that no source answered; it does not mean that the address is safe. The address is sent to the active breach sources:

| Source | Credentials in `.env` |
|--------|-----------------------|
| HIBP (Have I Been Pwned) | `HIBP_API_KEY` (required) |
| LeakCheck | Public API without a key; `LEAKCHECK_API_KEY` optional |
| IntelX | None |
| DeHashed | `DEHASHED_USERNAME` and `DEHASHED_API_KEY`; otherwise the public website |
| Snusbase | `SNUSBASE_API_KEY` |
| GitHub code search | `GITHUB_TOKEN` |
| Local database | Files in `data/breaches/`; build an index with `uv run python tools/import_breaches.py <file>` |

Enable, disable or reorder sources under `osint.breach_sources` in `config.json`. The `paste` source is only a placeholder.

The local importer stores addresses and source filenames in an owner-only
SQLite index. Existing indexes created by earlier versions may still hold raw
credentials. Build a fresh index from the original lists to remove those
fields from the lookup database.

### Phone

Validates the number, shows location, carrier and line type, then searches the web for up to three spellings. See [Phone Intelligence](PHONE_INTELLIGENCE.md).

### IP

- Classifies IPv4 and IPv6 addresses. Private and reserved addresses only get their type, without external lookups.
- Queries ipinfo.io and ipwho.is without API keys, plus reverse DNS. Reverse DNS is skipped in Tor mode to prevent DNS leaks.
- Cloud hints come from a few AWS and Google Cloud address prefixes; VPN and proxy hints from the reverse DNS name. Both are hints, not proof.
- Coordinates are approximate.

### Domain

- Resolves A/AAAA, MX, TXT, NS and CNAME records plus reverse DNS. MX, TXT and NS need the `osint` extra.
- Shows hosting location and network from ipwho.is, map links and whether port 443 is open.
- There is no WHOIS lookup, certificate inspection or subdomain enumeration. To find indexed subdomains, search `site:*.example.com`.
- Domains that resolve to private addresses are skipped. Tor mode skips local DNS and the port check.

### Username

Checks 12 platforms through public pages. See [Social Intelligence](SOCIAL_INTELLIGENCE.md).

### Company

Write a plain request such as `analyse company Acme Corp`. See [Company Intelligence](COMPANY_INTELLIGENCE.md).

### AI suggestions

Searches without an entity operator also show a detected entity type and up to three alternative queries. They need a working language model, which can be any configured provider.

## More Examples

```bash
site:linkedin.com "Example Corp"                          # company profiles
site:example.com intext:"contact" OR inurl:contact         # contact pages
site:example.com filetype:pdf                              # documents
site:example.com intext:"@example.com"                     # published addresses
site:github.com intext:"machine learning" -tensorflow      # exclude a term
username:john_doe site:github.com                          # platform scan plus a GitHub search
```

## Compliance & Limits

| Query type | Hourly limit | Key under `osint` in `config.json` |
|------------|--------------|------------------------------------|
| Email | 50 | `email_search_limit` |
| Phone | 50 | `phone_search_limit` |
| All other OSINT queries | 100 | `general_osint_limit` |

Limits use a sliding one-hour window per user and are shared between processes. A query that contains several types uses each quota. Further search settings are in the [configuration reference](../guides/CONFIG_REFERENCE.md).

**Blocked terms:** `password`, `hack`, `crack`, `exploit`, `stalk`, `spy` and `surveillance`, including forms such as "hacking" or "passwords". Other words that merely contain them, such as "Spyder" or "hackathon", are allowed.

**Stored data:** Audit logs in `data/osint_logs/` contain keyed hashes instead of the query. Separately, email, IP, domain and username lookups are saved automatically in `data/memory.json`, and queries with their answers in `data/session.json`. Both files are private to your user account and git-ignored, but not encrypted. Use `recall` to view and `forget` to remove memory entries.

**REST API:** `POST /osint/query` and `POST /osint/company`, see the [API guide](../guides/API_USAGE.md).

## Troubleshooting

| Issue | Solution |
|-------|----------|
| Terms not accepted | Start `./run.sh` and type `accept` |
| Rate limit exceeded | Wait until older queries leave the one-hour window, or raise the limit in `config.json` |
| Query blocked | Remove the blocked term |
| Little phone data, no MX/TXT/NS records | `uv sync --extra osint` |
| Breach status `UNKNOWN` | Check the network, credentials and `osint.breach_sources` |
| No AI suggestions | Start Ollama (`ollama serve`) or check the configured provider |
| Social platforms time out or are missing | A platform may block or rate-limit requests, or forbid them in `robots.txt` |
| IP data incomplete | One of the free services may be unavailable; the other results are still shown |
