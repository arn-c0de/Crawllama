# Search Engine Limitations

> **Status:** Current | **Version:** v1.4.12 | **Last Updated:** 2027-01-01 | **Last Reviewed:** 2027-01-01

---

**Navigation:** [Home](../../README.md) | [Docs](../README.md) | [Search Improvements](SEARCH_IMPROVEMENTS.md) | [Config Reference](CONFIG_REFERENCE.md)

---

## DuckDuckGo Result Limit

DuckDuckGo (through the `ddgs` library) often returns only about **10 results**, even if `max_results` is higher. CrawlLama does not fetch further pages. The log line `Found N usable results from M DuckDuckGo hits` shows how many arrived.

`max_results` is set separately for web and OSINT searches (default 25 each):

```json
{
  "search": { "max_results": 25 },
  "osint": { "max_results": 25 }
}
```

## Getting More Results

**Use another provider first:**

```json
{
  "search": {
    "provider": "serper",
    "fallback_providers": ["duckduckgo"]
  }
}
```

| Provider | API key | Results per search |
|----------|---------|--------------------|
| DuckDuckGo | none | about 10 |
| Brave | `BRAVE_API_KEY` from https://brave.com/search/api/ | about 20 |
| Serper | `SERPER_API_KEY` from https://serper.dev/ | up to about 100 |
| SearXNG | none, needs your own instance | one result page, depends on its engines |

Set the key as an environment variable or in `.env`. Free quotas and prices change; check the provider's current plan.

### SearXNG

[SearXNG](https://docs.searxng.org/) is a metasearch engine you can run yourself. CrawlLama needs its JSON format, which is off by default. In the `settings.yml` of the instance:

```yaml
search:
  formats: [html, json]
```

Set the address in `.env` and the provider in `config.json`:

```bash
SEARXNG_URL=http://127.0.0.1:8888
```

```json
{
  "search": { "provider": "searxng", "fallback_providers": ["duckduckgo"] }
}
```

- Plain HTTP works only for `localhost` and literal private IP addresses; anything else needs HTTPS.
- **Tor mode:** a local instance asks the search engines over its own connection, which CrawlLama cannot route through Tor. It is therefore skipped until `SEARXNG_USES_TOR=true` confirms that the instance uses Tor itself (`outgoing.proxies` in its `settings.yml`). A remote instance is reached through Tor.

**Or split the search** into several specific queries:

```
site:example.com product
site:example.com service
site:example.com contact
```

With a Brave or Serper key set, company searches run one after another because these providers limit the request rate.

See [Search Improvements](SEARCH_IMPROVEMENTS.md) for fallback order and ranking profiles.
