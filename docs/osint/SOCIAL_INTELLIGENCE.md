# Social Media Intelligence (OSINT)

> **Status:** Current | **Version:** v1.4.12 | **Last Updated:** 2026-12-04 | **Last Reviewed:** 2026-12-04

---

**Navigation:** [Home](../../README.md) | [Docs](../README.md) | [OSINT Guide](OSINT_USAGE.md) | [Context Usage](OSINT_CONTEXT_USAGE.md) | [Health](../health/HEALTH_MONITORING.md)

---

## Overview

The Social Intelligence module extends CrawlLama's OSINT capabilities with comprehensive social media analysis and monitoring.

## Features

### 1. Username Analysis
- **Cross-platform Search**: Verification of usernames across 12 social media platforms
- **Format Validation**: Automatic validation of usernames against platform-specific rules
- **Variation Search**: Detection of common username variants (e.g., username2024, username_official)
- **Confidence Score**: Assessment of identity match probability (0-100 scale, percentage)

### 2. Email-based Profile Discovery
- **Username Extraction**: Automatic extraction of potential usernames from email addresses
- **Domain Analysis**: Search for corporate social media accounts based on email domain
- **Cross-Reference**: Linking email addresses with social media profiles

### 3. Activity Monitoring
- **Sentiment Analysis**: Assessment of social media activity tone
- **Activity Level**: Measurement of posting frequency and engagement
- **Time Series Analysis**: Monitoring behavioral patterns over time

### 4. Risk Assessment
- **Anomaly Detection**: Identification of unusual patterns (e.g., too many/few profiles)
- **Fake Account Detection**: Indicators of potential fake accounts
- **Privacy Scoring**: Assessment of privacy settings

## Supported Platforms

| Platform | Public Web Check | API Integration | Username Pattern |
|----------|------------------|-----------------|------------------|
| Twitter | Supported | Planned | 1-15 characters, A-Z, 0-9, _ |
| Instagram | Supported | Planned | 1-30 characters, A-Z, 0-9, _, . |
| LinkedIn | Supported | Optional (`--extra linkedin`) | 3-100 characters, A-Z, 0-9, - |
| Facebook | Supported | Planned | 5-50 characters, A-Z, 0-9, . |
| GitHub | Supported | Public API | 1-39 characters, A-Z, 0-9, - |
| Reddit | Supported | Public endpoints | 3-20 characters, A-Z, 0-9, _, - |
| YouTube | Supported | Public endpoints | 1-100 characters, A-Z, 0-9, _, - |
| TikTok | Supported | Public endpoints | 1-24 characters, A-Z, 0-9, _, . |
| Twitch | Supported | Public endpoints | 4-25 characters, A-Z, 0-9, _ |
| Telegram | Supported | Public endpoints | 5-32 characters, A-Z, 0-9, _ |
| Discord | Pattern validation | None | 2-32 characters, A-Z, 0-9, _ |
| Pinterest | Supported | Public endpoints | 3-30 characters, A-Z, 0-9, _ |

## Usage

### Basic Username Analysis

```python
from core.osint.social_intel import SocialIntelligence

async def analyze_user():
 social = SocialIntelligence()

 # Analyze a username
 results = await social.analyze_username(
 username="john_doe",
 platforms=["twitter", "instagram", "github"]
 )

 print(f"Found on {results['summary']['platforms_with_presence']} platforms")

 # Generate report
 report = social.generate_social_report(results)
 print(report)
```

### Email-based Search

```python
async def search_by_email():
 social = SocialIntelligence()

 # Discover profiles based on email
 results = await social.discover_profiles_by_email("john.doe@company.com")

 print(f"Username matches: {len(results['username_matches'])}")
 for match in results['username_matches']:
 print(f" - {match['platform']}: {match['url']}")
```

### Activity Monitoring

```python
async def monitor_activity():
 social = SocialIntelligence()

 # Monitor social media activity
 activity = await social.monitor_social_activity(
 username="target_user",
 platforms=["twitter", "instagram"]
 )

 print(f"Activity level: {activity['activity_level']}")
 print(f"Sentiment: {activity['overall_sentiment']}")
```

## CLI Integration

The Social Intelligence module is integrated into the CrawlLama interactive prompt via OSINT operators (run `./run.sh` or `uv run python main.py` and enter):

```bash
# Analyze username
username:john_doe

# Handle shorthand (routes to Social Intelligence)
@john_doe

# Email-based search (also discovers social profiles)
email:john@example.com
```
> **Note:** Single plain words without `username:` or `@` do not trigger a 12-platform social scan.

## Credentialed API Access

Social lookups currently use **public endpoints** only — no Twitter or Instagram API keys are required or read from `config.json`. The sole optional credentialed integration today is the **LinkedIn API** below (configured via `LINKEDIN_EMAIL` and `LINKEDIN_PASSWORD` in `.env`). Official API integrations for other platforms are listed on the [Roadmap](#roadmap).

## LinkedIn API (Optional)

By default, LinkedIn profile detection uses **web scraping** (no extra dependencies, no credentials required). For enhanced LinkedIn intelligence, you can optionally install the `linkedin-api` package.

### Default: Web Scraping
- No additional setup needed
- Works out of the box with `uv sync`
- Checks profile URLs via HTTP requests
- Extracts basic data from HTML (name, headline, location)

### Optional: LinkedIn API
- Provides richer profile data (connections, industry, full summary)
- Requires a LinkedIn account (email + password)
- The optional API client requires Python 3.12 or later. Python 3.11 uses the web fallback.

**Installation:**
```bash
uv sync --extra linkedin
```

**Configuration (environment variables in `.env`):**
```
LINKEDIN_EMAIL=your_linkedin_email@example.com
LINKEDIN_PASSWORD=your_linkedin_password
```

**Security Warning:**
- Never commit LinkedIn credentials to version control
- Use `.env` file (already in `.gitignore`) or environment variables
- Consider using a dedicated LinkedIn account for OSINT operations

**Terms of Service Notice:**
Using the `linkedin-api` library involves unofficial access to LinkedIn data.
This may violate LinkedIn's Terms of Service. This feature is provided for
authorized security research, threat intelligence, and compliance/due diligence
purposes only. Users are responsible for ensuring their use complies with
applicable laws and LinkedIn's ToS.

### How It Works
When `linkedin-api` is installed and credentials are configured:
1. LinkedIn lookups first try the API for richer data
2. If the API call fails, web scraping is used as fallback
3. All other platforms continue using web scraping as before

When `linkedin-api` is **not** installed:
1. LinkedIn lookups use web scraping (same as all other platforms)
2. No errors or warnings - the system gracefully falls back

## Privacy & Compliance

 **Important Notes on Legal Use:**

- **Allowed**: Security research, threat intelligence, investigative journalism
- **Prohibited**: Stalking, harassment, illegal surveillance
- **Logging**: All OSINT operations are logged for compliance purposes
- **Privacy**: Respect for GDPR, CCPA, and local privacy laws

## Output Formats

### JSON Structure

```json
{
 "username": "john_doe",
 "platforms_found": [
 {
 "platform": "github",
 "username": "john_doe",
 "url": "https://github.com/john_doe",
 "exists": true,
 "profile_data": {
 "display_name": "John Doe",
 "verified": false,
 "follower_count": 150
 },
 "last_checked": 1698765432.0
 }
 ],
 "summary": {
 "total_platforms_checked": 12,
 "platforms_with_presence": 3,
 "confidence_score": 25.0,
 "risk_indicators": ["Multiple username variations found"]
 }
}
```

### Report Format

```
╔══════════════════════════════════════════════════════════════╗
║ SOCIAL MEDIA INTELLIGENCE REPORT ║
╚══════════════════════════════════════════════════════════════╝

Target Username: john_doe
Analysis Date: 2025-10-24 15:30:45

SUMMARY:
├─ Platforms Found: 3/12
├─ Confidence Score: 25.0%
└─ Risk Level: LOW

PLATFORMS WITH PRESENCE:
├─ GITHUB: https://github.com/john_doe
├─ TWITTER: https://twitter.com/john_doe
└─ LINKEDIN: https://linkedin.com/in/john_doe

USERNAME VARIATIONS FOUND:
├─ john_doe_2024: 2 platform(s)
└─ john_doe_official: 1 platform(s)
```

## Performance & Limits

- **Concurrent Requests**: Maximum 5 parallel platform checks
- **Rate Limiting**: Automatic consideration of API limits
- **Timeout**: 15 seconds per platform check
- **Caching**: Results are cached for 1 hour
- **Batch Processing**: Support for bulk analysis

## Testing

```bash
# Run social intelligence tests
uv run pytest tests/osint/test_social_intel.py -v

# Coverage report
uv run pytest tests/osint/test_social_intel.py --cov=core.osint.social_intel
```

## Troubleshooting

### Common Issues

1. **Timeout Errors**:
 - Solution: Increase `session_timeout` in configuration
 - Default: 15 seconds

2. **Rate Limiting**:
 - Solution: Implement longer pauses between requests
 - Use API keys for higher limits

3. **False Positives**:
 - Solution: Use stricter validation patterns
 - Cross-reference with multiple indicators

### Debug Mode

```python
import logging
logging.getLogger("crawllama").setLevel(logging.DEBUG)
```

## Roadmap

### Planned Features (v1.5+)

- **Graph-based Analysis**: Visualization of social media connections
- **ML-based Classification**: Automatic categorization of accounts
- **Real-time Monitoring**: Live monitoring of social media activities
- **Deepfake Detection**: Detection of manipulated profile images
- **Behavioral Analysis**: Detection of bot accounts and coordinated campaigns

### API Extensions

- **LinkedIn API**: Optional LinkedIn profile lookup (available now - see above)
- **Facebook Graph API**: Advanced Facebook analysis
- **Instagram Basic Display**: Official Instagram integration
- **TikTok Research API**: TikTok data analysis
- **Telegram Bot API**: Telegram channel monitoring
