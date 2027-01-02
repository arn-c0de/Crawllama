"""Section formatters for osint_search text output (pure dict -> list[str])."""
from collections.abc import Callable
from functools import cache

from core.osint.module import IntelModule, intel_module


@cache
def _module(query_type: str) -> IntelModule:
    """The module that renders results of *query_type*; formatting keeps no state."""
    return intel_module(query_type)


def _format_email_section(email_data: dict) -> list[str]:
    """Format single-email intelligence results (canonical shared layout)."""
    return [_module('email_intelligence').format(email_data), ""]


def _format_batch_section(
    noun: str,
    batch_data: dict,
    extra_summary: list[str],
    error_label: Callable[[dict], str],
    describe: Callable[[dict], str],
) -> list[str]:
    """Shared layout of the batch sections: summary block, then one numbered row per item."""
    summary = batch_data['summary']
    lines = [
        f"═══ Batch {noun} Intelligence ═══",
        f"Total {noun}s Analyzed: {batch_data['analyzed']}/{batch_data['total']}",
        "Summary:",
        f"  ✅ Valid: {summary['valid']}",
        f"  ❌ Invalid: {summary['invalid']}",
        *extra_summary,
        "",
        "Individual Results:",
    ]
    for i, item in enumerate(batch_data['results'], 1):
        if 'error' in item:
            lines.append(f"  {i}. ❌ {error_label(item)}: {item['error']}")
        else:
            lines.append(f"  {i}. {describe(item)}")
    lines.append("")
    return lines


def _valid_mark(item: dict) -> str:
    return "✅" if item.get('valid') else "❌"


def _describe_batch_email(item: dict) -> str:
    disp = "🗑️" if item.get('disposable') else ""
    return f"{_valid_mark(item)} {disp} {item['email']} - {item.get('domain', 'N/A')}"


def _describe_batch_phone(item: dict) -> str:
    # Invalid numbers have these fields too, set to None
    ptype = item.get('type') or 'Unknown'
    country = item.get('country') or 'Unknown'
    formatted = item.get('formatted') or item.get('input') or 'N/A'
    return f"{_valid_mark(item)} {formatted} - {country} ({ptype})"


def _format_email_batch_section(batch_data: dict) -> list[str]:
    """Format batch email intelligence results."""
    summary = batch_data['summary']
    return _format_batch_section(
        "Email",
        batch_data,
        [
            f"  🗑️  Disposable: {summary['disposable']}",
            f"  📊 Total Variations: {summary['total_variations']}",
        ],
        error_label=lambda item: item['email'],
        describe=_describe_batch_email,
    )


def _format_phone_section(phone_data: dict) -> list[str]:
    """Format single-phone intelligence results (canonical shared layout)."""
    return [_module('phone_intelligence').format(phone_data), ""]


def _format_phone_batch_section(batch_data: dict) -> list[str]:
    """Format batch phone intelligence results."""
    summary = batch_data['summary']
    return _format_batch_section(
        "Phone",
        batch_data,
        [
            f"  📱 Mobile: {summary['mobile']}",
            f"  📞 Landline: {summary['landline']}",
            f"  🌍 Countries: {', '.join(summary['countries'])}",
        ],
        error_label=lambda item: item.get('phone', item.get('input', 'Unknown')),
        describe=_describe_batch_phone,
    )


def _format_ip_section(ip_data: dict) -> list[str]:
    """Format IP intelligence results; a failed search has no report fields."""
    if 'error' in ip_data:
        return [f"❌ IP Analysis Error: {ip_data.get('error', 'Unknown error')}"]
    return [_module('ip_intelligence').format(ip_data)]


def _format_social_section(social_data: dict) -> list[str]:
    """Format social media intelligence results.

    The short section of the tool, not the module's full report: the data is
    the tool's result around the module's analysis.
    """
    lines = ["═══ Social Intelligence ═══"]
    if 'error' in social_data:
        lines.append(f"Error: {social_data.get('error', 'Unknown error')}")
        lines.append("")
        return lines

    lines.append(f"Username: {social_data.get('username', 'Unknown')}")
    lines.append(
        f"Platforms Found: {social_data.get('platforms_found', 0)} / {social_data.get('total_platforms', 0)}"
    )

    social_intel = social_data.get('social_intelligence', {})
    found_profiles = [
        _describe_profile(data) for data in social_intel.get('platforms_found', [])
    ]
    if found_profiles:
        lines.append("\nProfiles Found:")
        lines.extend(f"  {profile}" for profile in found_profiles)
    else:
        lines.append("No profiles found on searched platforms")
    if social_intel.get('platforms_unchecked'):
        lines.append(f"No answer from: {', '.join(social_intel['platforms_unchecked'])}")

    summary = social_intel.get('summary', {})
    if summary:
        lines.append(f"\nSummary: Searched {summary.get('total_platforms_checked', 0)} platforms")
    lines.append("")
    return lines


def _describe_profile(data: dict) -> str:
    """Build a one-line description of a found social profile."""
    info = f"✓ {data.get('platform', 'unknown').title()}"
    profile = data.get('profile_data') or {}
    if profile.get('display_name'):
        info += f" - {profile['display_name']}"
    followers = profile.get('follower_count') or profile.get('followers')
    if followers:
        info += f" ({followers} followers)"
    return info


def _format_suggestions_section(suggestions: dict) -> list[str]:
    """Format AI query suggestions; nothing if the model made none."""
    if not suggestions.get('variations') and not suggestions.get('operators'):
        return []
    lines = ["═══ AI Suggestions ═══"]
    if suggestions.get('variations'):
        lines.append("Query Variations:")
        lines.extend(f"  • {var}" for var in suggestions['variations'][:3])
    if suggestions.get('operators'):
        lines.append("Suggested Operators:")
        lines.extend(f"  • {op}: {val}" for op, val in suggestions['operators'].items())
    return lines


def _format_domain_section(domain_data: dict) -> list[str]:
    """Format domain intelligence results."""
    return [_module('domain_intelligence').format(domain_data)]


# Output order of the intelligence sections
_INTELLIGENCE_SECTIONS = (
    ('email', _format_email_section),
    ('email_batch', _format_email_batch_section),
    ('phone', _format_phone_section),
    ('phone_batch', _format_phone_batch_section),
    ('domain', _format_domain_section),
    ('ip', _format_ip_section),
    ('social', _format_social_section),
)


# Sections whose further results ("ip:a, b") are a plain list under "<key>_batch"
_LISTED_SECTIONS = frozenset({'domain', 'ip', 'social'})


def _format_section(key: str, data: dict, format_section: Callable[[dict], list[str]]) -> list[str]:
    """Format one result. A compliance denial ({'error', 'reason'}) has none of the
    fields the section formatters index, and must be shown, not hidden."""
    if isinstance(data, dict) and data.get('error') and 'reason' in data:
        return [
            f"═══ {key.replace('_', ' ').title()} ═══",
            f"✗ {data['error']}: {data.get('reason') or 'no reason given'}",
            "",
        ]
    return format_section(data)


def _format_intelligence_sections(result: dict) -> list[str]:
    """Format every intelligence section present in a process_query result."""
    intelligence = result.get('intelligence', {})
    lines: list[str] = []

    for key, format_section in _INTELLIGENCE_SECTIONS:
        if key in intelligence:
            lines.extend(_format_section(key, intelligence[key], format_section))
        for data in intelligence.get(f'{key}_batch', []) if key in _LISTED_SECTIONS else []:
            lines.extend(_format_section(key, data, format_section))
    if result.get('suggestions'):
        lines.extend(_format_suggestions_section(result['suggestions']))

    return lines
