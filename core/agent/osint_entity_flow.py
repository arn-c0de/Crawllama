"""Domain, IP and username OSINT sections (each remembered in the memory store).

Mixed into :class:`core.agent.osint_flow.OSINTFlow`; expects ``self.agent``.
"""
import logging

from core.memory_store import get_memory_store
from core.osint._common import run_async
from core.robustness import safe_execute
from utils.validators import sanitize_for_logging

logger = logging.getLogger("crawllama")


class EntityOSINTMixin:
    def _process_domain_intelligence(self, domain: str, domain_intel) -> list:
        logger.info(f"Processing domain intelligence: {domain}")

        success, domain_result = safe_execute(
            domain_intel.analyze_domain,
            domain,
            default={'valid': False, 'domain': domain},
            log_error=True
        )

        if not success or not domain_result:
            return ["⚠️ Domain analysis failed."]

        response_parts = ["\n═══ Domain Intelligence ═══\n"]

        success, formatted = safe_execute(
            domain_intel.format_results,
            domain_result,
            default="",
            log_error=True
        )

        if success and formatted:
            response_parts.append(formatted)
        else:
            response_parts.append(f"**Domain:** {domain_result.get('domain', domain)}")
            response_parts.append(f"**Valid:** {'✓' if domain_result.get('valid') else '✗'} {domain_result.get('valid', False)}")

            if domain_result.get('valid'):
                if domain_result.get('ips'):
                    response_parts.append(f"**IPs:** {', '.join(domain_result['ips'][:3])}")
                if domain_result.get('geolocation', {}).get('country'):
                    geo = domain_result['geolocation']
                    response_parts.append(
                        f"**Location:** {geo.get('city', 'Unknown')}, {geo.get('country', 'Unknown')}"
                    )
                response_parts.append(f"**Confidence:** {domain_result.get('confidence', 0):.2f}")

        if domain_result.get('valid'):
            try:
                memory_store = get_memory_store()
                clean_domain = domain_result.get('domain', domain)
                if '://' in clean_domain:
                    clean_domain = clean_domain.split('://')[1]
                if '/' in clean_domain:
                    clean_domain = clean_domain.split('/')[0]

                metadata = {
                    'source': 'osint_scan',
                    'ips': domain_result.get('ips', []),
                    'confidence': domain_result.get('confidence', 0)
                }

                if domain_result.get('geolocation'):
                    metadata['geolocation'] = domain_result['geolocation']

                memory_store.remember_domain(clean_domain, metadata=metadata)
                logger.info("Saved domain to memory")
            except Exception as mem_error:
                logger.error(f"Could not save domain to memory: {mem_error}")

        self.agent.session.last_search_query = f'domain:{domain}'
        logger.info(f"Processed domain intelligence for {sanitize_for_logging(domain, 'domain')}")

        return response_parts

    def _process_ip_intelligence(self, ip: str, ip_intel) -> list:
        logger.info(f"Processing IP intelligence: {ip}")

        try:
            ip_result = run_async(ip_intel.lookup_ip(ip))
        except Exception as e:
            logger.error(f"IP analysis failed: {e}")
            return ["⚠️ IP analysis failed."]

        response_parts = ["\n═══ IP Intelligence ═══\n"]

        success, formatted = safe_execute(
            ip_intel.format_results,
            ip_result,
            default="",
            log_error=True
        )

        if success and formatted:
            response_parts.append(formatted)
        else:
            response_parts.append(f"**IP:** {ip_result.get('ip', ip)}")
            response_parts.append(f"**Valid:** {'✓' if ip_result.get('valid') else '✗'} {ip_result.get('valid', False)}")

            if ip_result.get('valid'):
                response_parts.append(f"**Type:** {ip_result.get('type', 'Unknown')}")
                if ip_result.get('geolocation', {}).get('country'):
                    geo = ip_result['geolocation']
                    response_parts.append(
                        f"**Location:** {geo.get('city', 'Unknown')}, {geo.get('country', 'Unknown')}"
                    )
                if ip_result.get('geolocation', {}).get('isp'):
                    response_parts.append(f"**ISP:** {ip_result['geolocation']['isp']}")
                response_parts.append(f"**Confidence:** {ip_result.get('confidence_score', 0):.2f}")

        if ip_result.get('valid'):
            try:
                memory_store = get_memory_store()

                metadata = {
                    'source': 'osint_scan',
                    'type': ip_result.get('type', 'Unknown'),
                    'confidence': ip_result.get('confidence_score', 0)
                }

                if ip_result.get('geolocation'):
                    metadata['geolocation'] = ip_result['geolocation']
                if ip_result.get('network_info'):
                    metadata['network_info'] = ip_result['network_info']

                memory_store.remember_ip(ip_result.get('ip', ip), metadata=metadata)
                logger.info(f"Saved IP to memory: {ip}")
            except Exception as mem_error:
                logger.error(f"Could not save IP to memory: {mem_error}")

        self.agent.session.last_search_query = f'ip:{ip}'
        logger.info(f"Processed IP intelligence for {ip}")

        return response_parts

    def _process_username_intelligence(self, username: str, social_intel) -> list:
        logger.info(f"Processing username intelligence: {username}")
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
        else:
            response_parts.append("**Platforms found:** 0 (username not found on any platform)")

        # analyze_username() reports these under 'summary' (confidence in %);
        # read at the top level they were always 0
        summary = username_result.get('summary', {})
        presence = summary.get('confidence_score', 0)
        response_parts.append(f"\n**Total platforms checked:** {summary.get('total_platforms_checked', 0)}")
        response_parts.append(f"**Presence:** {presence:.0f}% of checked platforms")

        if platforms_found:
            try:
                memory_store = get_memory_store()

                metadata = {
                    'source': 'osint_scan',
                    'platforms_found': len(platforms_found),
                    'platforms': [p.get('platform') for p in platforms_found[:5]],
                    'confidence': presence / 100
                }

                memory_store.remember_username(username, metadata=metadata)
                logger.info(f"Saved username to memory: {username}")
            except Exception as mem_error:
                logger.error(f"Could not save username to memory: {mem_error}")

        self.agent.session.last_search_query = f'username:{username}'
        logger.info(f"Processed username intelligence for {username}")

        return response_parts
