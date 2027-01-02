# Search Improvements Guide

> **Status:** Current | **Version:** v1.4.12 | **Last Updated:** 2027-01-01 | **Last Reviewed:** 2027-01-01

Provider fallback, region targeting and result ranking of the web search. For result limits and API keys see [Search Limitations](SEARCH_LIMITATIONS.md).

## Provider Fallback

CrawlLama asks `search.provider` first and then each entry in `search.fallback_providers` until one returns usable results. The default order is DuckDuckGo, Brave, Serper. Brave and Serper need an API key and are skipped without one. SearXNG is used only if it is named in the configuration, see [SearXNG](SEARCH_LIMITATIONS.md#searxng). An unknown provider name in the configuration disables web search.

Results are checked for valid HTTP links, deduplicated, filtered against the domain blacklist (`data/blacklist.txt`) and cleaned of prompt-injection text. If all results are filtered out, the next provider is tried.

If a DuckDuckGo query names a domain or a hyphenated brand, CrawlLama also runs a `site:` search for a matching domain that is missing from the results.

## Region and Language

Use these operators inside a query:

| Operator | Example | Effect |
|----------|---------|--------|
| `region:` | `startup funding region:uk-en` | Search region as `xx-xx` |
| `country:` | `latest AI regulation country:us` | Mapped to a region; codes and English names of common countries |
| `lang:` | `privacy law updates lang:de` | Mapped to a region |

If several are given, `region:` wins over `country:`, and `country:` over `lang:`. Unknown values fall back to `search.region` (default `de-de`). The region applies to DuckDuckGo only; Brave and Serper receive the query without it.

## Ranking

Results are re-ranked locally by:

- exact phrase in title or snippet,
- matching words (title counts more than snippet) and how many query words are covered,
- domain trust: bonus for `.gov`, `.edu`, `.org` and Wikipedia, penalty for large social networks and betting sites,
- the original order as a tie-breaker.

| Profile | Selected by `auto` when |
|---------|-------------------------|
| `osint` | The query contains an operator such as `email:`, `site:` or `ip:` |
| `strict_factual` | The query contains a word such as `official`, `statistics`, `source` or `law` |
| `balanced` | Otherwise |

Override the profile in a query with `profile:` or `ranking:`, for example `official inflation report profile:strict_factual country:us`.

## Configuration

```json
{
  "search": {
    "provider": "duckduckgo",
    "fallback_providers": ["brave", "serper"],
    "region": "de-de",
    "ranking_profile": "auto",
    "timeout": 10
  },
  "osint": {
    "safesearch": "strict",
    "ranking_profile": "auto"
  }
}
```

`safesearch` accepts `off`, `moderate` and `strict` and applies to DuckDuckGo. OSINT searches use the provider, region and timeout of the `search` section.

The log shows the resolved profile and region of each DuckDuckGo search, but not the query.

## Relevant Files

- `tools/web_search.py` - providers and fallback
- `tools/search_options.py` - settings
- `tools/search_ranking.py` - regions, profiles and ranking
- `core/osint/query_parser.py` - OSINT operators
