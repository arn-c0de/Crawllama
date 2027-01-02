# Company History

> **Status:** Current | **Version:** v1.4.12 | **Last Updated:** 2027-01-02 | **Last Reviewed:** 2027-01-02

**Navigation:** [Home](../../README.md) | [Docs](../README.md) | [OSINT Guide](OSINT_USAGE.md) | [Company Intelligence](COMPANY_INTELLIGENCE.md)

Compares archived versions of a company's website from the [Wayback Machine](https://web.archive.org) and lists what changed: titles, menu entries, named managers, contact details, register numbers and the main address. It needs no API key and no language model.

## Usage

```text
archive-coverage:"Example Corp"                                  # which years have archived versions
company-history:"Example Corp" from:2015 to:2026                 # timeline
company-history:"Example Corp" domain:example.com from:2015      # names the website
company-history:example.com                                      # the whole time
```

Without `domain:` and without a domain as name, a web search looks for the website. Check the domain in the report: a wrong website gives a wrong history. `from:` and `to:` take four-digit years from 1996 and only count together with `company-history:`.

## REST API

| Endpoint | Input | Response |
|----------|-------|----------|
| `POST /osint/company/history` | JSON: `company_name`, optional `domain`, `from_year`, `to_year` | `status`, `company_name`, `domain`, `versions`, `available_years`, `skipped`, `timeline`, `report`, `elapsed_time` |
| `GET /osint/company/history/coverage` | Query: `company_name`, optional `domain` | `status`, `company_name`, `domain`, `first_snapshot`, `last_snapshot`, `total_snapshots`, `years`, `report`, `elapsed_time` |

`total_snapshots` and `years` count days with at least one archived version. If a lookup fails or is refused, `status` is `error` and `error` has the reason.

An entry of `timeline`:

| Field | Meaning |
|-------|---------|
| `date`, `after` | The version that first shows the change, and the compared version before it. The change happened in between |
| `category` | `website`, `rebrand`, `domain-change`, `leadership`, `product`, `contact`, `legal` or `acquisition` |
| `description` | What changed |
| `sources` | Addresses of both versions |
| `kind` | `verified`: both pages show it. `inferred`: a conclusion from it, such as a possible rebranding |
| `confidence` | 0.75 for verified and 0.5 for inferred entries, 0.2 more if the next version confirms it |

## How It Works

1. `WaybackProvider` in `core/osint/archive_provider.py` lists the first version of the home page in every year.
2. At most 12 versions are loaded, evenly spread and always with the first and the last. Each may add one linked imprint or about page on the same domain.
3. `CompanyHistoryIntelligence` in `core/osint/company_history.py` extracts the facts and compares each version with the one before. If the range reaches the current year, today's website is the last version.

Requests to the archive go only to `web.archive.org`, one every two seconds, and respect its `robots.txt`. Versions that fail are tried once more after a pause. Repeating a lookup loads only what is still missing. A lookup starts no new request after 120 seconds and reports the versions it left out. Lists and extracted facts are cached (`cache.ttl_hours`), never the HTML. Archive lookups count towards `osint.general_osint_limit`.

## Limits

- With Tor mode on, the archive may not answer. There is no fallback to a direct connection.
- Only the home page and one linked page are compared. A change elsewhere on the website is not found.
- "No longer shown" means exactly that. A removed menu entry can also be a redesign.
- Names and roles are recognized by fixed patterns in English and German text.
- Pages that build their text with JavaScript have little archived text.
