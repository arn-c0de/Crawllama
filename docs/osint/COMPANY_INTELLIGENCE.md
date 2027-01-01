# Company Intelligence Module - Developer Documentation

> **Status:** Current | **Version:** v1.4.12 | **Last Updated:** 2027-01-01 | **Last Reviewed:** 2027-01-01

**Navigation:** [Home](../../README.md) | [Docs](../README.md) | [OSINT Guide](OSINT_USAGE.md) | [Context Usage](OSINT_CONTEXT_USAGE.md) | [History Plan](COMPANY_HISTORY_PLAN.md)

`core/osint/company_intel.py` builds a company report from a plain-language request: business, leadership, structure and risk signals, the likely official domain and numbered sources.

## Usage

```text
Analyze company Siemens AG
analysiere firma BMW AG vorstand und struktur
Company Apple Inc ownership
Investigate company NVIDIA Corporation country:US lang:en
```

No OSINT operator is needed. Optional hints are `country:`, `region:` and `lang:`. Use `source N` to analyze a listed source ([details](OSINT_CONTEXT_USAGE.md)). The REST endpoint is `POST /osint/company`.

```python
from core.osint import CompanyIntelligence

intel = CompanyIntelligence(config={"search": {"region": "de-de"}})
analysis = intel.analyze_company("Analyze company Siemens AG board and structure")
print(analysis["official_domain"])
print(intel.format_report(analysis))
```

## Agent Flow

1. `check_company_osint_intent` in `core/agent/tools_flow.py` calls `is_company_intent(query)`. Queries with explicit OSINT operators take the operator route instead.
2. `handle_company_query` in `core/agent/osint_flow.py` runs the compliance check, `analyze_company` and `format_report`.
3. Sources are saved to the session and the likely official domain to memory.

## Public API

| Method | Purpose |
|--------|---------|
| `is_company_intent(query)` | Detects action phrases (`analyze company`, `analysiere firma`), legal forms (`AG`, `GmbH`, `Inc`, `LLC`) or a company word with a structure term. Ambiguous forms such as `ab`, `se` or `spa` have extra checks |
| `extract_company_name(query)` | Removes verbs, articles, words such as `company` or `firma`, inline hints and trailing topic words. Returns an empty string if nothing remains |
| `analyze_company(query)` | Runs searches and domain analysis, returns the result below |
| `report_sources(data)` | Selects up to 10 sources for the report |
| `format_report(data, *, sources=None)` | Returns the readable report, or a warning if `data` contains an error |

Configuration keys:

| Key | Default |
|-----|---------|
| `search.region` | `de-de` |
| `osint.ranking_profile` | `search.ranking_profile`, then `osint` |
| `osint.safesearch` | `strict` |
| `osint.context_max_results` | `6`, clamped to 5-10 |

## Search and Extraction

Five searches run, in parallel unless a Brave or Serper key is configured:

| Category | Query |
|----------|-------|
| Leadership | `"<company>" CEO OR CFO OR Vorstand OR Geschäftsführer executive team` |
| Structure | `"<company>" subsidiaries OR holding OR Tochtergesellschaften` |
| Risk | `"<company>" lawsuit OR fine OR sanction OR compliance` |
| Profile | `"<company>" about us products services what we do` |
| Business | `"<company>" Geschäftsfeld products services solutions was macht` |

Results that do not fit the company or category are dropped. Empty categories, except profile, are searched again on the likely official domain. Duplicate URLs are removed.

Signals come from titles and snippets:

- **Leadership:** CEO, CFO, CTO, COO, President, Chairman/Chairwoman, Vorstand, Geschäftsführer. Entries with names come first.
- **Structure:** subsidiary, holding, group, ownership, Tochter, Beteiligung.
- **Risk:** lawsuit, compliance, sanction, fraud, insolvency and German equivalents.

**Official domain:** each candidate domain is scored, and the best one is used only if its score is positive.

| Score | Condition |
|-------|-----------|
| -2 | Generic platform, news site or business directory |
| +4 | Domain name (at least 3 characters) is part of the company name |
| +1 | Domain name has at least 4 characters |
| +1 | Ending is `com`, `de`, `net`, `org`, `eu` or `io` |

Subdomains are ignored. `DomainIntelligence` then analyzes the selected domain.

## Output

```json
{
  "query": "Analyze company Siemens AG",
  "company_name": "Siemens AG",
  "official_domain": "siemens.com",
  "domains": ["reuters.com", "siemens.com"],
  "business_signals": ["..."],
  "leadership_signals": ["..."],
  "structure_signals": ["..."],
  "risk_signals": ["..."],
  "sources_by_category": {
    "leadership": [], "structure": [], "risk": [], "business": [],
    "profile": [{"category": "profile", "title": "...", "url": "...", "snippet": "..."}]
  },
  "source_count": 1,
  "domain_intelligence": {}
}
```

Without a recognizable name: `{"error": "No company name could be extracted from query."}`

## Limitations and Compliance

- Detection uses keywords, so unusual company names can be missed. Generic names can lead to a wrong domain.
- Signals come from search snippets and may be incomplete or wrong. Treat them as leads, not as legal conclusions.
- Quality depends on the available search providers and the ranking profile.
- Queries need accepted terms and use the general [OSINT limit](OSINT_USAGE.md#compliance--limits).

Tests: `uv run pytest tests/osint/test_company_intel.py -q`
