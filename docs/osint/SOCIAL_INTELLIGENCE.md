# Social Media Intelligence (OSINT)

> **Status:** Current | **Version:** v1.4.12 | **Last Updated:** 2027-01-01 | **Last Reviewed:** 2027-01-01

**Navigation:** [Home](../../README.md) | [Docs](../README.md) | [OSINT Guide](OSINT_USAGE.md) | [Context Usage](OSINT_CONTEXT_USAGE.md) | [Module README](../../core/osint/README.md)

Checks whether a username exists on 12 platforms and collects public profile data.

**Legal use:** Security research, threat intelligence and investigative journalism are allowed. Stalking, harassment and illegal surveillance are prohibited. Respect GDPR, CCPA and local privacy law. OSINT queries are logged, see [Compliance & Limits](OSINT_USAGE.md#compliance--limits).

## CLI Usage

```bash
username:john_doe           # all 12 platforms
email:john@example.com      # also checks the name part of the address
```

A bare `@john_doe` or a single word does not start a scan. The output lists each found platform with check method and URL, and a presence percentage.

## Supported Platforms

| Platform | Username pattern |
|----------|------------------|
| Twitter | 1-15 characters: letters, digits, `_` |
| Instagram | 1-30: letters, digits, `_`, `.` |
| LinkedIn | 3-100: letters, digits, `-` |
| Facebook | 5-50: letters, digits, `.` |
| GitHub | 1-39: letters, digits, `-` |
| Reddit | 3-20: letters, digits, `_`, `-` |
| YouTube | 1-100: letters, digits, `_`, `-` |
| TikTok | 1-24: letters, digits, `_`, `.` |
| Twitch | 4-25: letters, digits, `_` |
| Telegram | 5-32: letters, digits, `_` |
| Discord | 2-32: letters, digits, `_` |
| Pinterest | 3-30: letters, digits, `_` |

All platforms are checked through public URLs, for some of them including third-party mirrors. GitHub also uses its public API. Only the optional LinkedIn API uses credentials. No other social media API keys are read, and `config/social_intel_config.json` is currently unused.

## Python API

```python
import asyncio
from core.osint import SocialIntelligence

async def main():
    social = SocialIntelligence()

    result = await social.analyze_username("john_doe", platforms=["twitter", "github"])
    print(social.generate_social_report(result))

    by_email = await social.discover_profiles_by_email("john.doe@company.com")
    for match in by_email["username_matches"]:
        print(match["platform"], match["url"])

asyncio.run(main())
```

- Without `platforms`, all 12 are checked.
- `discover_profiles_by_email` also checks Twitter, LinkedIn and Facebook for accounts named after the email domain, except for freemail providers.
- `monitor_social_activity` is a placeholder that returns fixed values. Do not use it for analysis.

### Result

```json
{
  "username": "john_doe",
  "platforms_found": [
    {
      "platform": "github",
      "username": "john_doe",
      "url": "https://github.com/john_doe",
      "exists": true,
      "profile_data": {"display_name": "John Doe", "verified": false, "follower_count": 150},
      "last_checked": 1798765432.0
    }
  ],
  "platforms_not_found": [],
  "variations": [],
  "summary": {
    "total_platforms_checked": 12,
    "platforms_with_presence": 3,
    "confidence_score": 25.0,
    "risk_indicators": []
  }
}
```

- `confidence_score` is the percentage of checked platforms with a match. It is **not** the probability that the accounts belong to the same person.
- **Variations:** if fewer than three platforms match, forms such as `name_<year>`, `name<year>`, `name_official` and `name.official` are tried on the first three platforms.
- **Risk indicators:** more than 7 platforms, or more than 3 variation matches. The report shows LOW for none, MEDIUM for 1-2 and HIGH for more.

## LinkedIn API (Optional)

By default, LinkedIn profiles are checked through public web pages without credentials. The optional `linkedin-api` package adds name, headline, summary, location and connection count. It needs Python 3.12 or later and a LinkedIn account:

```bash
uv sync --extra linkedin
```

```
# .env
LINKEDIN_EMAIL=your_linkedin_email@example.com
LINKEDIN_PASSWORD=your_linkedin_password
```

The API is tried first and the web check is the fallback. Without the package or credentials, only the web check runs.

**Security warning:** Never commit LinkedIn credentials. Keep them in `.env` (git-ignored) or environment variables, and consider a dedicated account.

**Terms of Service notice:** `linkedin-api` accesses LinkedIn data unofficially and may violate LinkedIn's Terms of Service. It is provided only for authorized security research, threat intelligence, and compliance or due diligence. You are responsible for complying with applicable laws and LinkedIn's terms.

## Limits

- Up to five platforms are checked in parallel; requests to one platform run one after another.
- Requests time out after 15 seconds. In Python, change the `session_timeout` attribute of `SocialIntelligence`.
- `robots.txt` is respected. If it cannot be read because of a server or network error, the page is not checked.
- Profile results are not cached. Each page is limited to 5 MB.

## Troubleshooting

| Problem | Solution |
|---------|----------|
| Timeouts or missing platforms | Platforms may block automated requests. Retry later or check fewer platforms |
| False positives | Open the profile URL and compare other details; a matching name alone proves nothing |
| Details needed | `logging.getLogger("crawllama").setLevel(logging.DEBUG)` |

Tests: `uv run pytest tests/osint/test_social_intel.py -v`

## Roadmap

Not implemented: connection graphs, account classification, live activity monitoring, manipulated image and bot detection, and official Facebook, Instagram, TikTok and Telegram APIs.
