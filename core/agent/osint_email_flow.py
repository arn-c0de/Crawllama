"""Email OSINT: validation report, platform discovery, breach and leak sections.

Mixed into :class:`core.agent.osint_flow.OSINTFlow`; expects ``self.agent``.
"""
import logging

from core.agent.osint_entity_flow import remember_best_effort
from core.memory.breach import breach_date, breach_name
from core.osint._common import run_async
from core.osint.formatting import format_email_intelligence
from core.robustness import safe_execute
from utils.secure_hash import pii_log_id

logger = logging.getLogger("crawllama")


def _query_breach_sources(email: str) -> dict:
    """BreachManager.query_all() result, or an empty result if no source answered."""
    try:
        from core.osint.sources import create_default_manager
        return create_default_manager().query_all(email)
    except Exception as e:  # noqa: BLE001 - the checks report their own errors
        logger.warning(f"Breach source query failed: {e}")
        return {}


def _status_label(info: dict, hit_key: str, hit_label: str) -> str:
    """Summary label: ``hit_label`` if ``info[hit_key]``, else unknown (no
    source answered), incomplete (some did not) or clean."""
    if info.get(hit_key):
        return hit_label
    if info.get('inconclusive'):
        return '❔ UNKNOWN'
    return '❔ NO HITS (incomplete)' if info.get('sources_failed') else '✅ CLEAN'


def _append_incomplete_status(response_parts: list, title: str, info: dict) -> None:
    """Section for a check without hits that some sources did not answer: not clean either."""
    response_parts.append(f"**❔ {title}:** NO HITS, BUT INCOMPLETE")
    response_parts.append(
        f"These sources did not answer: {', '.join(info['sources_failed'])}. "
        "The address may still be listed there.\n"
    )


def _append_unknown_status(response_parts: list, title: str, source_kind: str) -> None:
    """Section for a check no source answered: unknown, explicitly not clean."""
    response_parts.append(f"**❔ {title}:** UNKNOWN")
    response_parts.append(f"No {source_kind} source could be queried, so this is NOT a clean result.\n")


class EmailOSINTMixin:
    def _process_email_intelligence(self, email: str, email_intel) -> list:
        logger.info(f"Processing email intelligence: {pii_log_id(email, 'email')}")
        response_parts = []

        success, email_result = safe_execute(
            email_intel.analyze_email,
            email,
            include_breaches=False,
            default={'valid': False, 'email': email},
            log_error=True
        )

        if not success or not email_result:
            response_parts.append("⚠️ Email analysis failed.")
            return response_parts

        response_parts.extend(self._format_email_results(email_result, email))

        if email_result.get('valid'):
            online_parts = self._search_email_online(email)
            response_parts.extend(online_parts)

        return response_parts

    def _format_email_results(self, email_result: dict, email: str) -> list:
        return format_email_intelligence(email_result, fallback_email=email)

    def _search_email_online(self, email: str) -> list:
        from core.osint.email_intel import EmailIntelligence
        from core.osint.email_vuln import EmailVulnerabilityIntel
        from core.osint.social_intel import SocialIntelligence

        response_parts = ["\n═══ Platform & Breach Analysis ═══\n"]
        logger.info(f"Analyzing email presence: {pii_log_id(email, 'email')}")

        try:
            # The platform lookup is independent of the breach checks: if it
            # fails, the more important breach result must still be reported.
            social_failed = False
            try:
                social_results = run_async(
                    SocialIntelligence().discover_profiles_by_email(email)
                )
            except Exception as e:  # noqa: BLE001 - any lookup failure, see above
                # request errors carry URLs with the address: log the type only
                logger.error(f"Social platform lookup failed: {type(e).__name__}")
                social_results, social_failed = {}, True
            # Query the breach sources ONCE for both checks: separately they
            # hit every source twice (LeakCheck's free tier allows 3/day).
            manager_results = _query_breach_sources(email)
            breach_info = EmailIntelligence().check_data_breaches(email, manager_results)
            vuln_info = EmailVulnerabilityIntel().check_vulnerability(email, manager_results)

            platform_count = self._append_social_platforms(response_parts, social_results)
            if social_failed:
                response_parts.append("**❔ Social Platforms:** UNKNOWN")
                response_parts.append("The platform lookup failed, so this is NOT a 'not found' result.\n")
            self._append_breach_section(response_parts, breach_info)
            self._append_vulnerability_section(response_parts, vuln_info)
            self._append_email_summary(response_parts, platform_count, breach_info, vuln_info, social_failed)
            self._persist_email_breach_data(email, breach_info, vuln_info)

        except Exception as e:
            logger.error(f"Error in email platform analysis: {e}", exc_info=True)
            # request errors from breach sources carry URLs with the address
            response_parts.append("**Error:** Could not complete analysis. See the log for details.")

        return response_parts

    def _append_social_platforms(self, response_parts: list, social_results: dict) -> int:
        matches = social_results.get('username_matches')
        if not matches:
            return 0

        response_parts.append("**🔍 Found on Social Platforms:**\n")
        platform_count = 0
        for match in matches:
            platform = match.get('platform', 'Unknown').title()
            url = match.get('url', '')
            profile_data = match.get('profile_data', {})

            response_parts.append(f"✓ **{platform}**")
            if profile_data.get('display_name'):
                response_parts.append(f"    Name: {profile_data['display_name']}")
            if url:
                response_parts.append(f"    URL: {url}")
            response_parts.append("")
            platform_count += 1
        return platform_count

    def _append_breach_section(self, response_parts: list, breach_info: dict) -> None:
        if not breach_info.get('pwned'):
            if breach_info.get('inconclusive'):
                _append_unknown_status(response_parts, "Breach Status", "breach")
                return
            if breach_info.get('sources_failed'):
                _append_incomplete_status(response_parts, "Breach Status", breach_info)
                return
            response_parts.append("**✅ Breach Status:** CLEAN")
            response_parts.append("No known data breaches found in the queried breach sources.\n")
            return

        response_parts.append("**⚠️ DATA BREACH ALERT:**\n")
        response_parts.append("**Status:** COMPROMISED")
        response_parts.append(f"**Breach Count:** {breach_info['breach_count']}")
        response_parts.append(f"**Paste Count:** {breach_info['paste_count']}")
        response_parts.append(f"**Severity:** {breach_info['severity'].upper()}")

        if breach_info.get('last_breach'):
            response_parts.append(f"**Last Breach:** {breach_info['last_breach']}")

        if breach_info.get('breaches'):
            response_parts.append("\n**Known Breaches:**")
            for i, breach in enumerate(breach_info['breaches'][:10], 1):
                breach_desc = breach.get('Description') or breach.get('description') or ''

                response_parts.append(f"  {i}. **{breach_name(breach)}** ({breach_date(breach)})")
                if breach_desc and len(breach_desc) > 0:
                    desc_preview = breach_desc[:150] + '...' if len(breach_desc) > 150 else breach_desc
                    response_parts.append(f"     {desc_preview}")

        if breach_info.get('recommendations'):
            response_parts.append("\n**🔒 Security Recommendations:**")
            response_parts.extend(f"  • {rec}" for rec in breach_info['recommendations'][:3])

        response_parts.append("")

    def _append_vulnerability_section(self, response_parts: list, vuln_info: dict) -> None:
        if not vuln_info.get('vulnerable'):
            if vuln_info.get('inconclusive'):
                _append_unknown_status(response_parts, "Vulnerability Status", "leak")
                return
            if vuln_info.get('sources_failed'):
                _append_incomplete_status(response_parts, "Vulnerability Status", vuln_info)
                return
            response_parts.append("**✅ Vulnerability Status:** NOT FOUND IN PUBLIC LISTS")
            response_parts.append("No email found in public credential dumps.\n")
            return

        response_parts.append("**🔓 VULNERABILITY ALERT (Public Lists):**\n")
        response_parts.append("**Status:** EXPOSED IN PUBLIC LISTS")
        response_parts.append(f"**Leak Count:** {vuln_info['leak_count']}")
        response_parts.append(f"**Severity:** {vuln_info['severity'].upper()}")
        response_parts.append(f"**Found in:** {', '.join(vuln_info['found_in'])}")

        if vuln_info.get('breach_sources'):
            response_parts.append("\n**📋 Leak Sources:**")
            for i, source in enumerate(vuln_info['breach_sources'][:5], 1):
                source_name = source.get('source', 'Unknown')
                source_type = source.get('type', 'unknown')
                response_parts.append(f"  {i}. {source_name} ({source_type})")

        response_parts.append("\n**🔐 Email Hashes (for anonymous lookup):**")
        response_parts.append(f"  MD5: {vuln_info['hashes']['md5']}")
        response_parts.append(f"  SHA1: {vuln_info['hashes']['sha1'][:16]}...")
        response_parts.append("")

    def _append_email_summary(
        self, response_parts: list, platform_count: int, breach_info: dict, vuln_info: dict,
        social_failed: bool = False,
    ) -> None:
        response_parts.append("**📊 Summary:**")
        response_parts.append(f"  • Platforms found: {'❔ UNKNOWN (lookup failed)' if social_failed else platform_count}")
        response_parts.append(
            f"  • Breach status: {_status_label(breach_info, 'pwned', '⚠️ COMPROMISED')}"
        )
        response_parts.append(
            f"  • Vulnerability status: {_status_label(vuln_info, 'vulnerable', '🔓 EXPOSED')}"
        )

        if social_failed:
            return  # presence is unknown: no "limited online presence" note
        if platform_count == 0 and not breach_info.get('pwned') and not vuln_info.get('vulnerable'):
            response_parts.append("\n**Note:** Limited online presence detected.")
            if any(info.get(key) for info in (breach_info, vuln_info) for key in ('inconclusive', 'sources_failed')):
                # Not every check answered: nothing is known about exposure.
                response_parts.append("Some breach checks did not answer, so exposure is unknown.")
            else:
                response_parts.append("This may indicate good privacy practices or a private email.")

    def _persist_email_breach_data(self, email: str, breach_info: dict, vuln_info: dict) -> None:
        def store(memory_store) -> str:
            memory_store.remember_email(email, metadata={'source': 'osint_scan'})
            memory_store.update_email_breach_info(email, breach_info, vuln_info)
            return f"Saved breach data to memory for: {pii_log_id(email, 'email')}"

        remember_best_effort("breach data", store)
