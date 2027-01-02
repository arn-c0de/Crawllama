"""Social Media Intelligence Module for OSINT.

Provides:
- Social media profile discovery
- Username enumeration
- Account validation
- Profile information extraction
- Cross-platform correlation
- Social graph analysis
- Sentiment and activity monitoring
"""

import asyncio
import json
import logging
import re
import time
from functools import partial
from typing import Any
from urllib.parse import unquote, urlparse, urlsplit

from bs4 import BeautifulSoup

from core.osint._common import DEFAULT_BROWSER_HEADERS, run_async
from core.osint.query_parser import FREEMAIL_DOMAINS
from core.osint.social_platforms import SOCIAL_PLATFORMS, USERNAME_VARIATIONS, SocialPlatform
from utils.http_response import response_text
from utils.patterns import HTML_PARSER
from utils.safe_fetch import DEFAULT_USER_AGENT, SafeFetcher
from utils.sanitize import sanitize_for_logging
from utils.validators import url_host
from utils.workers import bounded_map

# Optional LinkedIn API integration (graceful fallback to web scraping)
try:
    from core.osint import linkedin_api_intel
    _LINKEDIN_API_MODULE = True
except ImportError:
    _LINKEDIN_API_MODULE = False

_SECOND_LEVEL_SUFFIX_LABELS = frozenset({"co", "com", "org", "net", "gov", "ac", "edu"})


def _domain_name_label(domain: str) -> str:
    """Registrable name label of a domain, without subdomains and suffix."""
    parts = [p for p in domain.strip().lower().rstrip(".").split(".") if p]
    if len(parts) < 2:
        return parts[0] if parts else ""
    if len(parts) >= 3 and len(parts[-1]) == 2 and parts[-2] in _SECOND_LEVEL_SUFFIX_LABELS:
        return parts[-3]
    return parts[-2]


logger = logging.getLogger("crawllama")

# Numeric extract-pattern fields -> profile_data key they are stored under
_NUMERIC_PROFILE_FIELDS = {
    'followers': 'follower_count',
    'following': 'following_count',
    'posts': 'post_count',
    'repos': 'repos',
    'karma': 'karma',
}
# Platform names stripped from page titles ("Jane Doe - GitHub")
_TITLE_PLATFORM_NAMES = ('Twitter', 'Instagram', 'LinkedIn', 'Facebook', 'GitHub', 'YouTube')
# <meta> families copied into raw_data: (attribute holding the name, prefix)
_META_TAG_FAMILIES = (('property', 'og:'), ('name', 'twitter:'))
# Platforms probed for a domain's corporate accounts
_CORPORATE_PLATFORMS = ('twitter', 'linkedin', 'facebook')


def _starts_with(prefix: str, value: str | None) -> bool:
    """Attribute filter for BeautifulSoup: *value* is None for a tag without the attribute."""
    return value is not None and value.startswith(prefix)

_MAX_BIO_CHARS = 200
_MAX_TITLE_CHARS = 50
_REPORT_BIO_CHARS = 80
# Boxed title of the social report
_REPORT_BANNER = (
    "╔══════════════════════════════════════════════════════════════╗",
    "║                 SOCIAL MEDIA INTELLIGENCE REPORT            ║",
    "╚══════════════════════════════════════════════════════════════╝",
)
# Response size limit (MB) for profile pages
_PROFILE_MAX_SIZE_MB = 5
# Platforms probed at the same time. Platforms share no hosts, and the requests
# to one platform stay sequential, so no host sees more load than before.
_MAX_PARALLEL_PLATFORMS = 5
# Only these answers mean that a profile does not exist. 403, 429, LinkedIn's 999
# and the like refuse the request.
_MISSING_PROFILE_STATUS = (404, 410)


def _linkedin_profile_data(profile: dict, **raw_extra) -> dict:
    """Map a LinkedIn API profile onto the common ``profile_data`` shape."""
    return {
        'display_name': profile.get('display_name'),
        'bio': profile.get('bio'),
        'location': profile.get('location'),
        'verified': False,
        'raw_data': {'source': 'linkedin_api', **raw_extra},
    }


class SocialIntelligence:
    """Social Media OSINT capabilities."""

    def __init__(self):
        """Initialize social intelligence."""
        self.platforms = SOCIAL_PLATFORMS
        self.session_timeout = 15
        self.headers = {**DEFAULT_BROWSER_HEADERS, 'User-Agent': DEFAULT_USER_AGENT}
        self._fetcher = SafeFetcher(user_agent=DEFAULT_USER_AGENT)
        self._robots = self._fetcher.throttler.robots_checker
        # Check LinkedIn API availability
        self.linkedin_api_ready = (
            _LINKEDIN_API_MODULE
            and linkedin_api_intel.is_ready()
        )
        if self.linkedin_api_ready:
            logger.info("Social Intelligence initialized with LinkedIn API + web scraping")
        elif _LINKEDIN_API_MODULE and linkedin_api_intel.is_available():
            logger.info("Social Intelligence initialized (LinkedIn API installed but credentials not set, using web scraping)")
        else:
            logger.info("Social Intelligence initialized with web scraping (install linkedin-api for API features)")

    async def analyze_username(self, username: str, platforms: list[str] | None = None) -> dict:
        """
        Comprehensive username analysis across social platforms.

        Args:
            username: Username to analyze
            platforms: List of platforms to check (default: all)

        Returns:
            Dictionary with analysis results:
            {
                'username': str,
                'platforms_found': List[Dict],
                'platforms_not_found': List[str],
                'platforms_unchecked': List[str],  # refused, redirected to a login, timed out
                'variations': List[Dict],
                'summary': Dict
            }
        """
        logger.info(f"Starting social analysis for username: {sanitize_for_logging(username, 'user_id')}")

        if platforms is None:
            platforms = list(self.platforms.keys())

        results: dict[str, Any] = {
            'username': username,
            'platforms_found': [],
            'platforms_not_found': [],
            'platforms_unchecked': [],
            'variations': [],
            'summary': {
                'total_platforms_checked': len(platforms),
                'platforms_with_presence': 0,
                'confidence_score': 0.0,
                'risk_indicators': []
            }
        }

        known = []
        for platform in platforms:
            if platform in self.platforms:
                known.append(platform)
            else:
                logger.warning(f"Unknown platform: {platform}")

        # Results keep the order of the requested platforms
        for platform, (profile_data,) in zip(known, await self._probe_usernames([username], known), strict=True):
            if profile_data is None:
                results['platforms_not_found'].append(platform)
                logger.debug(f"Username invalid for {platform}")
            elif profile_data['exists']:
                results['platforms_found'].append(profile_data)
                results['summary']['platforms_with_presence'] += 1
            elif profile_data.get('unchecked'):
                results['platforms_unchecked'].append(platform)
            else:
                results['platforms_not_found'].append(platform)

        # A platform that gave no answer says nothing about the username
        unchecked = results['platforms_unchecked']
        results['summary']['total_platforms_checked'] -= len(unchecked)

        # Check common variations if original username not found on major platforms
        if results['summary']['platforms_with_presence'] < 3:
            # Top 3 platforms, without those that already refused the original name
            answering = [platform for platform in platforms[:3] if platform not in unchecked]
            variations = await self._check_username_variations(username, answering)
            results['variations'] = variations

        # Calculate confidence score
        total_checked = results['summary']['total_platforms_checked']
        found = results['summary']['platforms_with_presence']
        results['summary']['confidence_score'] = (found / total_checked) * 100 if total_checked > 0 else 0

        # Risk assessment
        results['summary']['risk_indicators'] = self._assess_risk_indicators(results)

        logger.info(f"Social analysis completed: {found}/{total_checked} platforms")
        return results

    async def discover_profiles_by_email(self, email: str) -> dict:
        """
        Discover social media profiles associated with an email address.

        Args:
            email: Email address to search

        Returns:
            Dictionary with discovered profiles
        """
        logger.info(f"Starting profile discovery for email: {sanitize_for_logging(email, 'email')}")

        local_part, _, domain = email.strip().rpartition('@') if '@' in email else (email, '', '')
        domain = domain.lower()
        # "max+news@..." is a sub-address of "max": the tag is not part of a username
        username = local_part.split('+', 1)[0] or local_part

        results = {
            'email': email,
            'extracted_username': username,
            'domain': domain,
            'direct_matches': [],
            'username_matches': [],
            'domain_analysis': {}
        }

        # Check if email username exists on social platforms
        username_results = await self.analyze_username(username)
        results['username_matches'] = username_results['platforms_found']

        # Domain analysis for corporate/organization profiles
        # Not for mail providers (web.de, gmx.de, proton.me, ...): their brand's
        # social accounts say nothing about the person behind the address.
        if domain and domain not in FREEMAIL_DOMAINS:
            domain_analysis = await self._analyze_domain_social_presence(domain)
            results['domain_analysis'] = domain_analysis

        return results

    def _validate_username_format(self, username: str, pattern: str) -> bool:
        """Validate username format against platform-specific pattern."""
        try:
            return bool(re.match(pattern, username))
        except re.error:
            logger.error(f"Invalid regex pattern: {pattern}")
            return False

    async def _check_platform_presence(self, username: str, platform: str) -> dict:
        """Check if username exists on a specific platform using multiple methods."""
        platform_data = self.platforms[platform]
        templates = platform_data.get('check_urls', [platform_data['url_pattern']])
        check_urls = [template.format(username=username) for template in templates]
        result = self._new_presence_result(username, platform, platform_data)

        # For LinkedIn, try API first if available
        if platform == 'linkedin' and self.linkedin_api_ready:
            # Blocking client: keep it off the event loop shared by the other probes
            if await asyncio.to_thread(self._try_linkedin_api, username, result):
                return result

        for i, check_url in enumerate(check_urls):
            method_name = f"method_{i+1}_{url_host(check_url)}"
            result['methods_tried'].append(method_name)

            if await self._probe_profile_url(check_url, method_name, platform, result, check_urls):
                break

        # No further detection method exists: the LinkedIn API, the only
        # alternative, was already asked above when it is available.
        if not result['exists'] and 'linkedin_api' not in result['methods_tried']:
            logger.debug(f"Alternative detection attempted on {platform}")

        return result

    @staticmethod
    def _new_presence_result(username: str, platform: str, platform_data: SocialPlatform) -> dict:
        """Build the initial presence-check result dictionary."""
        return {
            'platform': platform,
            'username': username,
            'url': platform_data['url_pattern'].format(username=username),
            'exists': False,
            'profile_data': {},
            'last_checked': time.time(),
            'error': None,
            # Until the platform itself confirms or denies the profile
            'unchecked': True,
            'methods_tried': [],
            'success_method': None
        }

    def _try_linkedin_api(self, username: str, result: dict) -> bool:
        """Look up a LinkedIn profile via the API; update result and report success."""
        result['methods_tried'].append('linkedin_api')
        try:
            profile = linkedin_api_intel.get_profile(username)
            if not profile:
                return False

            result['exists'] = True
            result['unchecked'] = False
            result['success_method'] = 'linkedin_api'
            result['profile_data'] = {
                **_linkedin_profile_data(profile, title=profile.get('title', '')),
                'follower_count': profile.get('connections'),
            }
            return True
        except Exception as e:
            logger.debug(f"LinkedIn API lookup failed, falling back to web scraping: {type(e).__name__}")
            return False

    async def _probe_profile_url(
        self,
        check_url: str,
        method_name: str,
        platform: str,
        result: dict,
        check_urls: list[str],
    ) -> bool:
        """Probe a single profile URL; update result and report whether it exists."""
        try:
            # Check robots.txt first for ethical scraping
            if not await self._check_robots_permission(check_url):
                # Robots.txt blocked - use debug level instead of info
                logger.debug("Robots.txt disallows access to a %s profile", platform)
                result['methods_tried'][-1] += "_robots_blocked"
                return False

            def allowed_profile(url: str) -> bool:
                return _shows_profile(url, check_urls)

            # Try HEAD request first (faster)
            response = await asyncio.to_thread(
                self._fetcher.head, check_url, headers=self.headers, timeout=self.session_timeout,
                max_size_mb=_PROFILE_MAX_SIZE_MB, allow_client_errors=True, redirect_allowed=allowed_profile,
            )
            if response is None:
                return False
            matches_profile = allowed_profile(response.url)
            if response.status_code in _MISSING_PROFILE_STATUS:
                # A mirror such as nitter.net does not know every profile
                if matches_profile and _same_site(response.url, result['url']):
                    result['unchecked'] = False
                return False
            if response.status_code != 200 or not matches_profile:
                return False

            result['exists'] = True
            result['unchecked'] = False
            result['success_method'] = method_name

            # Get full content for data extraction
            response = await asyncio.to_thread(
                self._fetcher.get, check_url, headers=self.headers, timeout=self.session_timeout,
                max_size_mb=_PROFILE_MAX_SIZE_MB, redirect_allowed=allowed_profile,
            )
            if response is not None and response.status_code == 200 and allowed_profile(response.url):
                result['profile_data'] = self._extract_profile_data(response_text(response), platform)
            return True

        except TimeoutError:
            logger.warning("Timeout checking a %s profile", platform)
            return False
        except Exception as e:
            logger.debug("Error checking a %s profile (%s)", platform, type(e).__name__)
            return False

    async def _check_username_variations(self, base_username: str, platforms: list[str]) -> list[dict]:
        """Check common username variations across platforms (non-recursive)."""
        variations_found = []
        current_year = str(time.localtime().tm_year)

        variations = [
            (template, variation)
            for template in USERNAME_VARIATIONS[:5]  # Check top 5 variations
            # Skip if it's the same as original
            if (variation := template.format(username=base_username, year=current_year)) != base_username
        ]
        known = [platform for platform in platforms[:3] if platform in self.platforms]  # Top 3 platforms only
        # Probe directly WITHOUT calling analyze_username (prevents recursion)
        probes = await self._probe_usernames([variation for _, variation in variations], known)

        for index, (variation_template, variation) in enumerate(variations):
            for platform, found in zip(known, probes, strict=True):
                profile_data = found[index]
                if profile_data and profile_data['exists']:
                    variations_found.append({
                        'variation': variation,
                        'template': variation_template,
                        'platform': platform,
                        'profile_data': profile_data
                    })

        return variations_found

    async def _analyze_domain_social_presence(self, domain: str) -> dict:
        """Analyze corporate social media presence based on domain."""
        # The name label of the host ("examplecorp" for www.examplecorp.co.uk).
        # Chained str.replace removed ".de"/".com" anywhere in the name
        # ("example.dev" -> "examplev") and so probed a stranger's handle.
        domain_name = _domain_name_label(domain)

        results: dict[str, Any] = {
            'domain': domain,
            'corporate_accounts': [],
            'official_presence': False
        }

        # Check for official corporate accounts (directly, no recursion)
        corporate_usernames = [domain_name, f"official{domain_name}", f"{domain_name}official"]

        known = [platform for platform in _CORPORATE_PLATFORMS if platform in self.platforms]
        probes = await self._probe_usernames(corporate_usernames[:2], known)  # Limit to 2 variations
        for row in zip(*probes, strict=True):  # one row per username
            for profile_data in row:
                if profile_data and profile_data['exists']:
                    results['corporate_accounts'].append(profile_data)
                    results['official_presence'] = True

        return results

    async def _probe_usernames(self, usernames: list[str], platforms: list[str]) -> list[list[dict | None]]:
        """Probe every username on each known platform; one result list per platform.

        Platforms run in parallel, the usernames of one platform in sequence.
        """
        async def probe(platform: str) -> list[dict | None]:
            return [await self._probe_platform(username, platform) for username in usernames]

        return await bounded_map(platforms, probe, _MAX_PARALLEL_PLATFORMS)

    async def _probe_platform(self, username: str, platform: str) -> dict | None:
        """Check *username* on a known *platform*; None if the name is invalid there."""
        pattern = self.platforms[platform]['username_pattern']
        if not self._validate_username_format(username, pattern):
            return None
        return await self._check_platform_presence(username, platform)

    def _extract_profile_data(self, content: str, platform: str) -> dict:
        """Extract detailed profile information from HTML content."""
        platform_data = self.platforms.get(platform)
        extract_patterns = platform_data.get('extract_patterns', {}) if platform_data else {}

        profile_data: dict[str, Any] = {
            'display_name': None,
            'bio': None,
            'follower_count': None,
            'following_count': None,
            'post_count': None,
            'verified': False,
            'location': None,
            'website': None,
            'join_date': None,
            'raw_data': {}
        }

        try:
            # Use BeautifulSoup for better HTML parsing
            soup = BeautifulSoup(content, HTML_PARSER)

            self._apply_extract_patterns(profile_data, content, extract_patterns)

            # Generic extraction fallbacks
            if not profile_data['display_name']:
                # Try title tag
                title = soup.find('title')
                if title:
                    profile_data['display_name'] = self._clean_title(title.get_text())

            # Look for meta description
            if not profile_data['bio']:
                meta_desc = soup.find('meta', attrs={'name': 'description'})
                description = meta_desc.get('content', '') if meta_desc else None
                if isinstance(description, str):
                    profile_data['bio'] = description[:_MAX_BIO_CHARS]

            # Extract additional metadata
            profile_data['raw_data'].update(self._extract_metadata(soup, platform))

            # Verification is only reported from the platform-specific 'verified'
            # pattern above: generic words like "badge"/"official" appear on
            # nearly every page and marked every profile as verified.

        except Exception as e:
            logger.error(f"Error extracting profile data for {platform}: {e}")

        return profile_data

    @staticmethod
    def _apply_extract_patterns(profile_data: dict, content: str, extract_patterns: dict[str, str]) -> None:
        """Fill *profile_data* from the platform-specific regex patterns."""
        for field, pattern in extract_patterns.items():
            matches = re.search(pattern, content, re.IGNORECASE | re.DOTALL)
            if not matches:
                continue
            if field in _NUMERIC_PROFILE_FIELDS:
                try:
                    profile_data[_NUMERIC_PROFILE_FIELDS[field]] = int(matches.group(1).replace(',', ''))
                except Exception:
                    profile_data['raw_data'][field] = matches.group(1)
            elif field == 'verified':
                profile_data['verified'] = True
            else:
                profile_data[field] = matches.group(1).strip()

    def _assess_risk_indicators(self, analysis_results: dict) -> list[str]:
        """Assess potential risk indicators from social analysis."""
        risk_indicators = []

        found_count = analysis_results['summary']['platforms_with_presence']

        if found_count == 0 and not analysis_results.get('platforms_unchecked'):
            risk_indicators.append("No social media presence found")
        elif found_count > 7:
            risk_indicators.append("Extensive social media presence")

        # Check for suspicious patterns in variations
        if len(analysis_results['variations']) > 3:
            risk_indicators.append("Multiple username variations found")

        return risk_indicators

    async def _check_robots_permission(self, url: str) -> bool:
        """Check if robots.txt allows access to the URL (cached per host).

        A denied or failed lookup forbids access. HTTP 404 and 410 mean there
        is no robots file.
        """
        return await asyncio.to_thread(self._robots.can_fetch, url)

    def _clean_title(self, title: str) -> str:
        """Clean and extract username from page title."""
        # Remove common suffixes/prefixes
        title = title.strip()

        # Remove platform names
        for platform_name in _TITLE_PLATFORM_NAMES:
            title = title.replace(f" - {platform_name}", "")
            title = title.replace(f" | {platform_name}", "")
            title = title.replace(f" ({platform_name})", "")

        # Extract name before (@username) pattern
        match = re.match(r'^([^(@]+)', title)
        if match:
            return match.group(1).strip()

        return title[:_MAX_TITLE_CHARS]  # Limit length

    def _extract_metadata(self, soup: BeautifulSoup, platform: str) -> dict:
        """Extract additional metadata from HTML soup."""
        metadata: dict[str, Any] = {}

        try:
            # Open Graph ("og:title" -> og_title) and Twitter Card data
            for attr, prefix in _META_TAG_FAMILIES:
                tags = soup.find_all('meta', attrs={attr: partial(_starts_with, prefix)})
                for tag in tags:
                    name = tag.get(attr, '')
                    content = tag.get('content', '')
                    if content and isinstance(name, str):
                        metadata[f"{prefix[:-1]}_{name.replace(prefix, '')}"] = content

            # Look for JSON-LD structured data
            json_ld_scripts = soup.find_all('script', type='application/ld+json')
            for script in json_ld_scripts:
                if script.string is None:
                    continue
                try:
                    data = json.loads(script.string)
                    if isinstance(data, dict):
                        metadata['structured_data'] = data
                        break
                except (json.JSONDecodeError, TypeError, ValueError):
                    continue

        except Exception as e:
            logger.debug(f"Metadata extraction error: {e}")

        return metadata

    def search_username_across_platforms(self, username: str, platforms: list[str] | None = None) -> dict:
        """Synchronous wrapper for username search (all platforms by default)."""
        return run_async(self.analyze_username(username, platforms))

    def analyze(self, target: str) -> dict:
        """IntelModule entry point: the search itself is asynchronous."""
        return self.search_username_across_platforms(target)

    def format(self, result: dict) -> str:
        """IntelModule report."""
        return self.generate_social_report(result)

    def generate_social_report(self, analysis_results: dict) -> str:
        """Generate a comprehensive human-readable social intelligence report."""
        username = analysis_results['username']
        found_count = analysis_results['summary']['platforms_with_presence']
        total_count = analysis_results['summary']['total_platforms_checked']
        confidence = analysis_results['summary']['confidence_score']

        depth = 'LinkedIn API + Web Scraping' if self.linkedin_api_ready else 'Enhanced Free Scraping (No API Keys Required)'
        summary = analysis_results['summary']

        lines = [
            "",
            *_REPORT_BANNER,
            "",
            f"🎯 Target Username: {username}",
            f"📅 Analysis Date: {time.strftime('%Y-%m-%d %H:%M:%S')}",
            f"🔍 Analysis Depth: {depth}",
            "",
            "📊 SUMMARY:",
            f"├─ Platforms Found: {found_count}/{total_count}",
            f"├─ Confidence Score: {confidence:.1f}%",
            "├─ Detection Methods: Multiple URL checking, HTML parsing, metadata extraction",
            f"└─ Risk Level: {_risk_level_label(len(summary['risk_indicators']))}",
            "",
            "🌐 PLATFORMS WITH PRESENCE:",
        ]

        for platform_data in analysis_results['platforms_found']:
            lines += _format_platform_entry(platform_data)

        if analysis_results.get('platforms_unchecked'):
            lines.append(f"├─ ❔ No answer from: {', '.join(analysis_results['platforms_unchecked'])}")

        if analysis_results.get('variations'):
            lines += ["", "🔄 USERNAME VARIATIONS FOUND:"]
            for variation in analysis_results['variations']:
                url = (variation.get('profile_data') or {}).get('url', '')
                lines.append(f"├─ {variation['variation']} on {variation['platform']}: {url}")

        if summary.get('risk_indicators'):
            lines += ["", "⚠️  RISK INDICATORS:"]
            lines += [f"├─ {indicator}" for indicator in summary['risk_indicators']]

        total_methods = sum(len(p.get('methods_tried', [])) for p in analysis_results['platforms_found'])
        lines += [
            "",
            "🔧 TECHNICAL DETAILS:",
            f"├─ Total Detection Attempts: {total_methods}",
            "├─ Robots.txt Compliance: ✅ Checked",
            "├─ HTML Parsing: ✅ BeautifulSoup + Regex",
            "├─ Metadata Extraction: ✅ OpenGraph + Twitter Cards",
            "└─ Alternative URLs: ✅ Multiple endpoints per platform",
            "",
            "💡 RECOMMENDATIONS:",
        ]
        if found_count == 0:
            lines += [
                "├─ Consider checking username variations or typos",
                f"├─ Try searching with quotes: \"{username}\"",
            ]
        elif found_count > 7:
            lines += [
                "├─ High social media presence detected",
                "├─ Consider cross-referencing profile information",
            ]
        # The report ends with a line break
        lines += ["└─ Use OSINT tools for deeper investigation", ""]

        return "\n".join(lines)

def _same_site(url: str, platform_url: str) -> bool:
    """True if *url* is on the platform's own host or one of its subdomains."""
    host, platform_host = urlparse(url).hostname or '', urlparse(platform_url).hostname or ''
    return host == platform_host or host.endswith(f".{platform_host}")


def _shows_profile(final_url: str, check_urls: list[str]) -> bool:
    """Match the queried account against a configured HTTPS profile route."""
    parsed = urlsplit(final_url)
    if parsed.scheme != "https" or not parsed.hostname or parsed.port not in (None, 443) or parsed.username is not None:
        return False
    path = unquote(parsed.path).rstrip("/").casefold()
    return any(
        parsed.hostname == candidate.hostname and parsed.query == candidate.query
        and path == unquote(candidate.path).rstrip("/").casefold()
        for candidate in map(urlsplit, check_urls)
    )


def _risk_level_label(indicator_count: int) -> str:
    """Traffic-light risk level from the number of risk indicators."""
    if indicator_count > 2:
        return '🔴 HIGH'
    if indicator_count > 0:
        return '🟡 MEDIUM'
    return '🟢 LOW'


def _format_platform_entry(platform_data: dict) -> list[str]:
    """Report lines for one platform with presence (URL plus profile details)."""
    profile = platform_data.get('profile_data', {})
    lines = [f"├─ {platform_data['platform'].upper()}: {platform_data['url']}"]

    if profile.get('verified'):
        lines.append("│  ├─ ✅ VERIFIED ACCOUNT")
    if profile.get('display_name'):
        lines.append(f"│  ├─ 👤 Name: {profile['display_name']}")
    if profile.get('bio'):
        bio = profile['bio']
        if len(bio) > _REPORT_BIO_CHARS:
            bio = bio[:_REPORT_BIO_CHARS] + "..."
        lines.append(f"│  ├─ 📝 Bio: {bio}")
    if profile.get('follower_count'):
        lines.append(f"│  ├─ 👥 Followers: {profile['follower_count']:,}")
    if profile.get('location'):
        lines.append(f"│  ├─ 📍 Location: {profile['location']}")
    if platform_data.get('success_method'):
        lines.append(f"│  └─ 🔧 Detection Method: {platform_data['success_method']}")
    else:
        lines.append(f"│  └─ 🔧 Methods Tried: {len(platform_data.get('methods_tried', []))}")
    return lines
