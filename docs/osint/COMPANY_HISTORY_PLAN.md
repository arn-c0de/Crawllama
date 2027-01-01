# Company History Intelligence — Implementation Plan

> **Status:** Planned (Not Implemented) | **Version:** v1.4.12 | **Last Updated:** 2027-01-01 | **Last Reviewed:** 2027-01-01

**Target module:** `core/osint/company_history.py` | **Related:** [Company Intelligence](COMPANY_INTELLIGENCE.md)

## Goal

[Company Intelligence](COMPANY_INTELLIGENCE.md) reports only the present state. This feature adds history: load archived snapshots of a company website from the Wayback Machine, compare them and produce a timeline of changes such as rebranding, leadership, products, and contact or legal details. Every event has a date, sources and a confidence value.

```text
archive-coverage:"Example Corp"                     # which years have snapshots
company-history:"Example Corp" from:2015 to:2026    # timeline
```

**Decisions**

- **Archive:** only Wayback at first, behind an `ArchiveProvider` interface so that archive.today or Common Crawl can follow without changes to the comparison.
- **Inference:** fixed rules produce *verified facts* (seen directly in a snapshot). An optional language model pass, off by default, adds *inferred changes* (such as "likely rebranding"). The two are always kept apart.
- The feature works without a language model, needs no API key, and its tests need no network.

## Existing Code to Reuse

| Concern | Code |
| --- | --- |
| HTTP with SSRF protection, rate limit, robots and circuit breaker | `SafeFetcher` in `utils/safe_fetch.py` with `allowed_domains={"web.archive.org"}` and `requests_per_second` |
| Cache | `CacheManager` in `core/cache.py`: cache snapshot lists and extracted data, **never raw HTML** |
| HTML parsing | `beautifulsoup4` and `utils/text_cleaner.py` |
| Parallel work | `parallel_map` in `utils/parallel_search.py` |
| Company and domain helpers | `core/osint/company_intel.py`: `_pick_likely_company_domain`, `_extract_leadership`, `_extract_host`, `_url_matches_domain`, `extract_company_name`, `_extract_inline_operator` |
| Operators | `SearchQuery` and `OSINTQueryParser` in `core/osint/query_parser.py` |
| Routing | `check_company_osint_intent` in `core/agent/tools_flow.py`; `handle_company_query` and `_save_company_session` in `core/agent/osint_flow.py` |
| REST | `CompanyOSINTRequest` in `api/models.py` and `/osint/company` in `api/routers/osint.py` |
| Tests | `tests/osint/test_company_intel.py` (mocked search) |

## New Files

### `core/osint/archive_provider.py`

- `Snapshot`: `timestamp` (YYYYMMDDhhmmss), `original_url`, `mimetype`, `statuscode`, `digest`, `archive_url`, `provider`.
- `ArchiveCoverage`: `domain`, `first_snapshot`, `last_snapshot`, `total_snapshots`, `years: dict[int, int]`, `provider`. JSON-serializable.
- `ArchiveProvider`: `list_snapshots(url, from_year, to_year) -> list[Snapshot]`, `fetch_snapshot(snapshot) -> str | None`, `coverage(url) -> ArchiveCoverage`.
- `WaybackProvider`:
  - **List:** `https://web.archive.org/cdx/search/cdx` with `output=json`, `fl=timestamp,original,mimetype,statuscode,digest`, `filter=statuscode:200`, `filter=mimetype:text/html`, `from=`, `to=`, a bounded `limit`, and `collapse=timestamp:4` for about one snapshot per year (`timestamp:6` gives one per month). The first JSON row is the header.
  - **Fetch:** `https://web.archive.org/web/<timestamp>id_/<original_url>`. The `id_` suffix returns the original content without Wayback's toolbar and rewriting.
  - **Coverage:** queries the full range without downloading HTML. `collapse=timestamp:4` shows which years exist but keeps only one row per year, so real per-year counts need a less collapsed or paginated query.
  - **Bounds from the configuration:** snapshots per run, response bytes, total run time.

### `core/osint/company_history.py`

`CompanyHistoryIntelligence(config)`; add it to `_EXPORTS` in `core/osint/__init__.py`.

| Method | Purpose |
| --- | --- |
| `is_history_intent(query)` | `company-history:` or phrases such as "history of", "previous website", "rebranding", "über die Jahre" |
| `is_coverage_intent(query)` | `archive-coverage:` or phrases such as "which years", "available snapshots", "welche Jahre", "wann archiviert" |
| `list_coverage(company_name, domain=None)` | Resolve the domain and return the coverage; helps to choose `from:` and `to:` |
| `format_coverage(coverage)` | First and last capture, total and a table per year |
| `analyze(company_name, domain=None, from_year=None, to_year=None)` | Resolve the domain, load, extract, compare, build the timeline. Without years, use the full range from `coverage()` within the snapshot limit |
| `_extract_snapshot(html, snapshot)` | Title, description, visible text, headings, outbound domains, emails, phones, imprint, leadership names, products; size-capped |
| `_build_timeline(extractions, current)` | Compare consecutive snapshots and the live page |
| `_score_confidence(...)` | Status 200, changed digest, number of confirming snapshots, direct observation or pattern match |
| `_infer_changes(...)` | Optional model pass (`history.use_llm`, default `false`); creates only inferred events |
| `format_report(data)` | Markdown with separate "Verified facts" and "Inferred changes" sections |

`TimelineEvent`: `date`, `category` (`rebrand`, `domain-change`, `leadership`, `product`, `contact`, `legal`), `description`, `sources` (archive links), `confidence`, `kind` (`verified` or `inferred`).

### `docs/osint/COMPANY_HISTORY.md`

User documentation in the style of `COMPANY_INTELLIGENCE.md`: prompts, operators, API, configuration, safety.

## Changes to Existing Files

| File | Change |
| --- | --- |
| `core/osint/query_parser.py` | Operators `company-history:`, `archive-coverage:` (quoted or plain), `from:` and `to:` (four digits); fields `company_history`, `archive_coverage`, `year_from`, `year_to`. `from:` and `to:` only count with a history query |
| `core/agent/constants.py` | Add `company-history:` and `archive-coverage:` to `OSINT_OPERATORS`; otherwise queries are not routed to OSINT |
| `core/agent/tools_flow.py` | `check_archive_coverage_intent` and `check_company_history_intent`. In `query_with_tools`, check coverage first, then history, then company. The general operator check runs before the company check, so the new operators must be handled before or inside it |
| `core/agent/osint_flow.py` | `handle_company_history_query` with the compliance check, domain memory and a `company_history` session entry; guard imports with `safe_execute` |
| `core/agent/agent.py` | `_handle_company_history_query` next to `_handle_company_osint_query` |
| `api/models.py` | `CompanyHistoryRequest`: `company_name`, optional `domain`, `from_year`, `to_year`, `region`, `lang`. Reuse the company validators; years from 1996 to the current year |
| `api/routers/osint.py` | The two endpoints below, with the same rate limit, principal, agent call and error handling as `/osint/company` |
| `cli/commands.py` | Help lines for both operators |
| `README.md`, `CHANGELOG.md`, version | Feature entry and version bump |

| Endpoint | Response |
| --- | --- |
| `POST /osint/company/history` | `status`, `company_name`, `domain`, `timeline`, `report`, `elapsed_time` |
| `GET /osint/company/history/coverage?company_name=...&domain=...` | `status`, `domain`, `first_snapshot`, `last_snapshot`, `total_snapshots`, `years`, `report` |

## Safety

- Archive requests go only to `web.archive.org` through a dedicated `SafeFetcher`, at about one request per second. The cache avoids repeated requests.
- Scripts and styles are stripped. Response size, snapshot count and run time are limited.
- Company, domain and years are validated (`sanitize_query`, patterns, year limits).

## Tests and Acceptance

`tests/osint/test_company_history.py` replaces `list_snapshots` and `fetch_snapshot` with mocks and covers:

- intent detection and operator parsing for both operators
- parsing of snapshot lists, including the header, invalid rows and empty domains; coverage counts
- extraction from sample HTML, and expected events from two snapshots
- confidence, separation of verified and inferred events, report format
- year limits

The feature is done when:

1. `uv run pytest tests/osint -q` passes without network access.
2. `archive-coverage:"Mozilla"` lists first and last capture, total and yearly counts without downloading HTML.
3. `company-history:"Mozilla" from:2005 to:2012` shows a dated timeline with archive links and separate verified and inferred sections.
4. `POST /osint/company/history` with `{"company_name": "Mozilla", "from_year": 2005, "to_year": 2012}` returns `timeline` and `report`.
5. Repeating a query uses the cache and sends no new archive requests.
6. The user documentation exists.
