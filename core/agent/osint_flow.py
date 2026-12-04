"""OSINT processing flow for SearchAgent."""
import logging

from core import telemetry
from core.agent.memory_forget import process_forget_command
from core.agent.osint_email_flow import EmailOSINTMixin
from core.agent.osint_entity_flow import EntityOSINTMixin
from core.agent.osint_phone_flow import PhoneOSINTMixin
from core.agent.osint_search_flow import SearchOSINTMixin
from core.memory_store import get_memory_store
from core.robustness import safe_execute
from utils.validators import sanitize_for_logging

logger = logging.getLogger("crawllama")


class OSINTFlow(EmailOSINTMixin, PhoneOSINTMixin, EntityOSINTMixin, SearchOSINTMixin):
    """OSINT query orchestration; per-entity processing lives in the mixins."""

    def __init__(self, agent):
        self.agent = agent

    def handle_osint_query(self, query: str) -> str:
        """
        Handle OSINT query with operators.
        Refactored: Main orchestrator method.
        """
        components = self._initialize_osint_components()
        if isinstance(components, str):
            return components

        parser, email_intel, phone_intel, domain_intel, ip_intel, social_intel, enhancer, compliance = components
        logger.info("OSINT query detected")

        parsed = self._parse_osint_query(parser, query)
        if isinstance(parsed, str):
            return parsed

        # Checked per lookup type: always "general_osint" meant the email and
        # phone limits never applied (and their usage stayed at 0). All types
        # in one call, so a refused type does not use up the others' quota.
        compliance_result = self._check_osint_compliance(compliance, query, self._osint_query_types(parsed))
        if compliance_result:
            return compliance_result

        logger.info("Parsed OSINT query")
        response_parts = []

        if parsed.email and email_intel:
            with telemetry.tool_span("osint.email", query):
                email_parts = self._process_email_intelligence(parsed.email, email_intel)
            response_parts.extend(email_parts)

        if parsed.phone and phone_intel:
            with telemetry.tool_span("osint.phone", query):
                phone_parts = self._process_phone_intelligence(parsed.phone, phone_intel)
            response_parts.extend(phone_parts)

        if parsed.domain and domain_intel:
            with telemetry.tool_span("osint.domain", query):
                domain_parts = self._process_domain_intelligence(parsed.domain, domain_intel)
            response_parts.extend(domain_parts)

        if parsed.ip and ip_intel:
            with telemetry.tool_span("osint.ip", query):
                ip_parts = self._process_ip_intelligence(parsed.ip, ip_intel)
            response_parts.extend(ip_parts)

        if parsed.username and social_intel:
            with telemetry.tool_span("osint.username", query):
                username_parts = self._process_username_intelligence(parsed.username, social_intel)
            response_parts.extend(username_parts)

        if parsed.forget_type:
            forget_parts = self._process_forget_command(parsed.forget_type, parsed.forget_value)
            response_parts.extend(forget_parts)

        if parsed.site or parsed.inurl or parsed.intext or parsed.intitle or parsed.filetype:
            with telemetry.tool_span("osint.advanced_search", query):
                search_parts = self._process_advanced_search(parser, parsed, query)
            response_parts.extend(search_parts)

        if not (parsed.email or parsed.phone or parsed.domain or parsed.ip or parsed.username) and enhancer:
            ai_parts = self._generate_ai_suggestions(enhancer, query)
            response_parts.extend(ai_parts)

        if not response_parts:
            response_parts.append("No OSINT operators detected or processed.")

        stats_parts = self._append_usage_stats(compliance)
        response_parts.extend(stats_parts)

        return "\n".join(response_parts)

    def handle_company_query(self, query: str) -> str:
        """Handle company-intelligence query without explicit OSINT operators."""
        try:
            from core.osint import CompanyIntelligence, OSINTCompliance
        except ImportError as e:
            logger.error(f"Failed to import company OSINT modules: {e}")
            return "⚠️ Company intelligence modules are not available."

        success, compliance = safe_execute(
            OSINTCompliance,
            config=self.agent.config,
            default=None,
            log_error=True
        )
        if not success or not compliance:
            return "⚠️ OSINT compliance could not be initialized."

        compliance_result = self._check_osint_compliance(compliance, query)
        if compliance_result:
            return compliance_result

        success, company_intel = safe_execute(
            CompanyIntelligence,
            config=self.agent.config,
            default=None,
            log_error=True
        )
        if not success or not company_intel:
            return "⚠️ Company intelligence could not be initialized."

        with telemetry.tool_span("osint.company", query):
            analysis = company_intel.analyze_company(query)
        report = company_intel.format_report(analysis)

        if not analysis.get("error"):
            self._save_company_session(analysis)

        # Persist likely domain for later follow-up in memory store.
        likely_domain = analysis.get("official_domain")
        if likely_domain:
            try:
                memory = get_memory_store()
                memory.remember_domain(
                    likely_domain,
                    metadata={
                        "source": "company_intelligence",
                        "query": sanitize_for_logging(query, "query")
                    }
                )
            except Exception as mem_error:
                logger.debug(f"Could not save company domain to memory: {mem_error}")

        stats_parts = self._append_usage_stats(compliance)
        return report + "\n" + "\n".join(stats_parts)

    def _initialize_osint_components(self):
        try:
            from core.osint import (
                DomainIntelligence,
                EmailIntelligence,
                IPIntelligence,
                OSINTCompliance,
                OSINTQueryParser,
                PhoneIntelligence,
                QueryEnhancer,
                SocialIntelligence,
            )
        except ImportError as e:
            logger.error(f"Failed to import OSINT modules: {e}")
            return "⚠️ OSINT features are not available. Modules missing."

        success, parser = safe_execute(OSINTQueryParser, default=None, log_error=True)
        if not success or not parser:
            return "⚠️ OSINT Parser could not be initialized."

        success, email_intel = safe_execute(EmailIntelligence, default=None, log_error=True)
        success, phone_intel = safe_execute(PhoneIntelligence, default=None, log_error=True)
        success, domain_intel = safe_execute(DomainIntelligence, default=None, log_error=True)
        success, ip_intel = safe_execute(IPIntelligence, default=None, log_error=True)
        success, social_intel = safe_execute(SocialIntelligence, default=None, log_error=True)
        success, enhancer = safe_execute(QueryEnhancer, self.agent.llm, default=None, log_error=False)
        success, compliance = safe_execute(OSINTCompliance, config=self.agent.config, default=None, log_error=True)

        if not compliance:
            return "⚠️ OSINT compliance could not be initialized."

        return (parser, email_intel, phone_intel, domain_intel, ip_intel, social_intel, enhancer, compliance)

    @staticmethod
    def _osint_query_types(parsed) -> list[str]:
        """Compliance query types (rate-limit buckets) a parsed query uses."""
        types = []
        if getattr(parsed, "email", None):
            types.append("email_search")
        if getattr(parsed, "phone", None):
            types.append("phone_search")
        general_fields = ("domain", "ip", "username", "site", "inurl", "intext", "intitle", "filetype", "forget_type")
        if not types or any(getattr(parsed, field, None) for field in general_fields):
            types.append("general_osint")
        return types

    def _check_osint_compliance(self, compliance, query: str, query_type: str | list[str] = "general_osint"):
        success, (allowed, reason) = safe_execute(
            compliance.check_query,
            query,
            "default",
            query_type,
            default=(False, "Compliance check failed"),
            log_error=True
        )

        if not success or not allowed:
            logger.warning("OSINT query blocked")
            if "terms of use" in reason.lower():
                return (
                    "⚠️ OSINT features must be activated first.\n\n"
                    "Restart CrawlLama to accept the terms, or accept the "
                    "terms manually in the configuration."
                )
            return f"⚠️ OSINT query blocked: {reason}"
        return None

    def _parse_osint_query(self, parser, query: str):
        success, parsed = safe_execute(
            parser.parse,
            query,
            default=None,
            log_error=True
        )
        if not success or not parsed:
            return f"⚠️ Error parsing OSINT query: {query}"
        return parsed

    def _process_forget_command(self, forget_type: str, forget_value: str) -> list:
        return process_forget_command(forget_type, forget_value)

    def _save_company_session(self, analysis: dict) -> None:
        """Store company intelligence results in the agent's session state."""
        try:
            # Flatten all sources into last_search_results so the agent session
            # (and its session.json) carries them in the standard format.
            all_sources = []
            seen_urls: set = set()
            for cat in ("profile", "leadership", "structure", "risk"):
                for src in analysis.get("sources_by_category", {}).get(cat, []):
                    url = src.get("url", "")
                    if url and url not in seen_urls:
                        seen_urls.add(url)
                        all_sources.append({
                            "title": src.get("title", ""),
                            "url": url,
                            "snippet": src.get("snippet", "")[:200],
                            "category": cat,
                        })

            self.agent.session.set_search_results(
                all_sources, f'company:{analysis.get("company_name", "")}'
            )
            domain = analysis.get("official_domain") or "unknown"
            self.agent.session.last_content = {
                "type": "company_intelligence",
                "subject": analysis.get("company_name", ""),
                "summary": (
                    f"Domain: {domain} | "
                    f"Sources: {analysis.get('source_count', 0)} | "
                    f"Leadership: {len(analysis.get('leadership_signals', []))} | "
                    f"Structure: {len(analysis.get('structure_signals', []))} | "
                    f"Risks: {len(analysis.get('risk_signals', []))}"
                ),
            }
            logger.debug("Company analysis stored in session state")
        except Exception as e:
            logger.debug("Could not update session with company analysis: %s", e)

    def _append_usage_stats(self, compliance) -> list:
        stats = compliance.get_usage_stats("default")
        remaining = stats['remaining_limits']
        limits = getattr(compliance, "rate_limits", {})
        parts = [
            "\n\n═══ Usage Stats ═══",
            f"Queries this hour: {stats['total_requests_last_hour']}",
            "Remaining limits:",
            # The configured limits, not the defaults
            f"  • Email: {remaining['email_search']}/{limits.get('email_search', 50)}",
            f"  • Phone: {remaining['phone_search']}/{limits.get('phone_search', 50)}",
            f"  • General: {remaining['general_osint']}/{limits.get('general_osint', 100)}"
        ]
        return parts
