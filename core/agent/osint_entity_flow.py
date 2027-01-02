"""Domain, IP and username OSINT sections (each remembered in the memory store).

Mixed into :class:`core.agent.osint_flow.OSINTFlow`; expects ``self.agent``.
"""
import logging
from collections.abc import Callable
from typing import Any

from core.agent.session import AgentHost
from core.memory_store import get_memory_store
from core.osint._common import run_async
from core.robustness import safe_execute
from utils.validators import sanitize_for_logging

logger = logging.getLogger("crawllama")


def _valid_line(result: dict) -> str:
    return f"**Valid:** {'✓' if result.get('valid') else '✗'} {result.get('valid', False)}"


def _location_line(geo: dict) -> str:
    return f"**Location:** {geo.get('city', 'Unknown')}, {geo.get('country', 'Unknown')}"


def _present(result: dict, *keys: str) -> dict:
    """The given entries of ``result`` that have a non-empty value."""
    return {key: result[key] for key in keys if result.get(key)}


def _format_or_fallback(formatter, result: dict, fallback) -> list:
    """Lines from ``formatter(result)``; ``fallback(result)`` if it fails or is empty."""
    success, formatted = safe_execute(formatter, result, default="", log_error=True)
    return [formatted] if success and formatted else fallback(result)


def remember_best_effort(what: str, store: Callable[[Any], str]) -> None:
    """Run ``store(memory_store)``; a failure is logged and never propagates.

    ``store`` does the writes and returns the log line for the success case.
    """
    try:
        logger.info(store(get_memory_store()))
    except Exception as mem_error:
        logger.error(f"Could not save {what} to memory: {mem_error}")


class EntityOSINTMixin:
    agent: AgentHost  # set by OSINTFlow.__init__

    def _process_domain_intelligence(self, domain: str, domain_intel) -> list:
        logger.info(f"Processing domain intelligence: {sanitize_for_logging(domain, 'domain')}")

        success, domain_result = safe_execute(
            domain_intel.analyze_domain,
            domain,
            default={'valid': False, 'domain': domain},
            log_error=True
        )

        if not success or not domain_result:
            return ["⚠️ Domain analysis failed."]

        response_parts = ["\n═══ Domain Intelligence ═══\n"]

        response_parts.extend(_format_or_fallback(
            domain_intel.format_results,
            domain_result,
            lambda result: self._domain_fallback_lines(result, domain),
        ))

        if domain_result.get('valid'):
            self._remember_domain(domain_result, domain)

        self.agent.session.last_search_query = f'domain:{domain}'
        logger.info(f"Processed domain intelligence for {sanitize_for_logging(domain, 'domain')}")

        return response_parts

    @staticmethod
    def _remember_domain(domain_result: dict, domain: str) -> None:
        """Save an analyzed domain to the memory store (best effort)."""
        def store(memory_store) -> str:
            clean_domain = domain_result.get('domain', domain)
            if '://' in clean_domain:
                clean_domain = clean_domain.split('://')[1]
            clean_domain = clean_domain.split('/')[0]

            metadata = {'source': 'osint_scan', **_present(domain_result, 'ips', 'geolocation')}
            # A failed DNS lookup must not replace the addresses of an earlier scan
            if domain_result.get('ips'):
                metadata['confidence'] = domain_result.get('confidence', 0)

            memory_store.remember_domain(clean_domain, metadata=metadata)
            return "Saved domain to memory"

        remember_best_effort("domain", store)

    @staticmethod
    def _domain_fallback_lines(domain_result: dict, domain: str) -> list:
        """Minimal domain report for when the module's own formatter fails."""
        lines = [f"**Domain:** {domain_result.get('domain', domain)}", _valid_line(domain_result)]
        if domain_result.get('valid'):
            if domain_result.get('ips'):
                lines.append(f"**IPs:** {', '.join(domain_result['ips'][:3])}")
            geo = domain_result.get('geolocation', {})
            if geo.get('country'):
                lines.append(_location_line(geo))
            lines.append(f"**Confidence:** {domain_result.get('confidence', 0):.2f}")
        return lines

    @staticmethod
    def _ip_fallback_lines(ip_result: dict, ip: str) -> list:
        """Minimal IP report for when the module's own formatter fails."""
        lines = [f"**IP:** {ip_result.get('ip', ip)}", _valid_line(ip_result)]
        if ip_result.get('valid'):
            lines.append(f"**Type:** {ip_result.get('type', 'Unknown')}")
            geo = ip_result.get('geolocation', {})
            if geo.get('country'):
                lines.append(_location_line(geo))
            if geo.get('isp'):
                lines.append(f"**ISP:** {geo['isp']}")
            lines.append(f"**Confidence:** {ip_result.get('confidence_score', 0):.2f}")
        return lines

    def _process_ip_intelligence(self, ip: str, ip_intel) -> list:
        logger.info(f"Processing IP intelligence: {sanitize_for_logging(ip)}")

        try:
            ip_result = run_async(ip_intel.lookup_ip(ip))
        except Exception as e:
            logger.error(f"IP analysis failed: {e}")
            return ["⚠️ IP analysis failed."]

        response_parts = ["\n═══ IP Intelligence ═══\n"]

        response_parts.extend(_format_or_fallback(
            ip_intel.format_results,
            ip_result,
            lambda result: self._ip_fallback_lines(result, ip),
        ))

        if ip_result.get('valid'):
            self._remember_ip(ip_result, ip)

        self.agent.session.last_search_query = f'ip:{ip}'
        logger.info(f"Processed IP intelligence for {sanitize_for_logging(ip)}")

        return response_parts

    @staticmethod
    def _remember_ip(ip_result: dict, ip: str) -> None:
        """Save an analyzed IP address to the memory store (best effort)."""
        def store(memory_store) -> str:
            metadata = {
                'source': 'osint_scan',
                'type': ip_result.get('type', 'Unknown'),
                **_present(ip_result, 'geolocation', 'network_info'),
            }
            # Rates the location: without one, keep the rating of an earlier scan
            if ip_result.get('geolocation'):
                metadata['confidence'] = ip_result.get('confidence_score', 0)

            memory_store.remember_ip(ip_result.get('ip', ip), metadata=metadata)
            return f"Saved IP to memory: {ip}"

        remember_best_effort("IP", store)

    def _process_username_intelligence(self, username: str, social_intel) -> list:
        logger.info(f"Processing username intelligence: {sanitize_for_logging(username, 'user_id')}")
        response_parts = []

        try:
            username_result = run_async(social_intel.analyze_username(username))
        except Exception as e:
            logger.error(f"Username analysis failed: {e}")
            return ["⚠️ Username analysis failed."]

        if not username_result:
            response_parts.append("⚠️ No username data found.")
            return response_parts

        response_parts.append("\n═══ Username / Social Media Intelligence ═══\n")
        response_parts.append(f"**Username:** {username_result.get('username', username)}")

        platforms_found = username_result.get('platforms_found', [])
        unchecked = username_result.get('platforms_unchecked', [])
        if platforms_found:
            response_parts.append(f"**Platforms found:** {len(platforms_found)}")
            response_parts.append("\n**Profile:**")
            for platform_data in platforms_found[:10]:
                platform_name = platform_data.get('platform', 'Unknown')
                profile_url = platform_data.get('url', '')
                method = platform_data.get('success_method')
                response_parts.append(f"  • **{platform_name}**" + (f" (via {method})" if method else ""))
                if profile_url:
                    response_parts.append(f"    URL: {profile_url}")
        elif unchecked:
            response_parts.append("**Platforms found:** 0 (incomplete, see below)")
        else:
            response_parts.append("**Platforms found:** 0 (username not found on any platform)")
        if unchecked:
            response_parts.append(
                f"**❔ No answer from:** {', '.join(unchecked)}. The username may exist there."
            )

        # analyze_username() reports these under 'summary' (confidence in %);
        # read at the top level they were always 0
        summary = username_result.get('summary', {})
        presence = summary.get('confidence_score', 0)
        response_parts.append(f"\n**Total platforms checked:** {summary.get('total_platforms_checked', 0)}")
        response_parts.append(f"**Presence:** {presence:.0f}% of checked platforms")

        if platforms_found:
            self._remember_username(username, platforms_found, presence, unchecked)

        self.agent.session.last_search_query = f'username:{username}'
        logger.info(f"Processed username intelligence for {sanitize_for_logging(username, 'user_id')}")

        return response_parts

    @staticmethod
    def _remember_username(
        username: str, platforms_found: list, presence: float, unchecked: list[str] | None = None
    ) -> None:
        """Save a username found on at least one platform to the memory store (best effort)."""
        def store(memory_store) -> str:
            platforms = [p.get('platform') for p in platforms_found]
            if unchecked:
                # No answer does not withdraw an earlier hit
                for entry in memory_store.get_all_usernames():
                    if entry['value'] == username.strip():
                        known = entry.get('metadata', {}).get('platforms', [])
                        platforms += [p for p in known if p in unchecked and p not in platforms]
            metadata = {
                'source': 'osint_scan',
                'platforms_found': len(platforms),
                'platforms': platforms[:5],
                'confidence': presence / 100
            }

            memory_store.remember_username(username, metadata=metadata)
            return f"Saved username to memory: {username}"

        remember_best_effort("username", store)
