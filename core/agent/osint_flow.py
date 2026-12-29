"""OSINT processing flow for SearchAgent."""
import logging
from dataclasses import dataclass
from typing import Any

from core import telemetry
from core.agent.memory_forget import process_forget_command
from core.agent.osint_email_flow import EmailOSINTMixin
from core.agent.osint_entity_flow import EntityOSINTMixin
from core.agent.osint_phone_flow import PhoneOSINTMixin
from core.agent.osint_search_flow import SearchOSINTMixin
from core.memory_store import get_memory_store
from core.robustness import safe_execute
from utils.patterns import unique_by_url
from utils.validators import sanitize_for_logging

logger = logging.getLogger("crawllama")

_COMPLIANCE_INIT_FAILED = "⚠️ OSINT compliance could not be initialized."


@dataclass(frozen=True)
class OSINTComponents:
    """OSINT collaborators for one query; optional ones are None if their init failed."""

    parser: Any
    compliance: Any
    email: Any = None
    phone: Any = None
    domain: Any = None
    ip: Any = None
    username: Any = None
    enhancer: Any = None


# (parsed-query field / OSINTComponents attribute, telemetry span, handler),
# in report order.
_ENTITY_HANDLERS = (
    ("email", "osint.email", "_process_email_intelligence"),
    ("phone", "osint.phone", "_process_phone_intelligence"),
    ("domain", "osint.domain", "_process_domain_intelligence"),
    ("ip", "osint.ip", "_process_ip_intelligence"),
    ("username", "osint.username", "_process_username_intelligence"),
)
_ADVANCED_SEARCH_FIELDS = ("site", "inurl", "intext", "intitle", "filetype")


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

        logger.info("OSINT query detected")

        parsed = self._parse_osint_query(components.parser, query)
        if isinstance(parsed, str):
            return parsed

        # Checked per lookup type: always "general_osint" meant the email and
        # phone limits never applied (and their usage stayed at 0). All types
        # in one call, so a refused type does not use up the others' quota.
        compliance_result = self._check_osint_compliance(
            components.compliance, query, self._osint_query_types(parsed)
        )
        if compliance_result:
            return compliance_result

        logger.info("Parsed OSINT query")
        response_parts = []

        for field, span_name, handler_name in _ENTITY_HANDLERS:
            value = getattr(parsed, field)
            intel = getattr(components, field)
            if value and intel:
                with telemetry.tool_span(span_name, query):
                    parts = getattr(self, handler_name)(value, intel)
                response_parts.extend(parts)

        if parsed.forget_type:
            response_parts.extend(self._process_forget_command(parsed.forget_type, parsed.forget_value))

        if any(getattr(parsed, field) for field in _ADVANCED_SEARCH_FIELDS):
            with telemetry.tool_span("osint.advanced_search", query):
                search_parts = self._process_advanced_search(components.parser, parsed, query)
            response_parts.extend(search_parts)

        has_entity = any(getattr(parsed, field) for field, *_ in _ENTITY_HANDLERS)
        if not has_entity and components.enhancer:
            response_parts.extend(self._generate_ai_suggestions(components.enhancer, query))

        if not response_parts:
            response_parts.append("No OSINT operators detected or processed.")

        response_parts.extend(self._append_usage_stats(components.compliance))

        return "\n".join(response_parts)

    def handle_company_query(self, query: str) -> str:
        """Handle company-intelligence query without explicit OSINT operators."""
        try:
            from core.osint import CompanyIntelligence, OSINTCompliance
        except ImportError as e:
            logger.error(f"Failed to import company OSINT modules: {e}")
            return "⚠️ Company intelligence modules are not available."

        compliance = self._init_compliance(OSINTCompliance)
        if not compliance:
            return _COMPLIANCE_INIT_FAILED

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

    def _init_compliance(self, compliance_cls):
        """The compliance checker for the agent's config, or None if it cannot be built."""
        return safe_execute(compliance_cls, config=self.agent.config, default=None, log_error=True)[1]

    def _initialize_osint_components(self) -> "OSINTComponents | str":
        """Build the OSINT collaborators, or return the error message to show."""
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

        def optional(factory, *args, log_error: bool = True, **kwargs):
            return safe_execute(factory, *args, default=None, log_error=log_error, **kwargs)[1]

        email_intel = optional(EmailIntelligence)
        phone_intel = optional(PhoneIntelligence)
        domain_intel = optional(DomainIntelligence)
        ip_intel = optional(IPIntelligence)
        social_intel = optional(SocialIntelligence)
        enhancer = optional(QueryEnhancer, self.agent.llm, log_error=False)
        compliance = self._init_compliance(OSINTCompliance)
        if not compliance:
            return _COMPLIANCE_INIT_FAILED

        return OSINTComponents(
            parser=parser,
            compliance=compliance,
            email=email_intel,
            phone=phone_intel,
            domain=domain_intel,
            ip=ip_intel,
            username=social_intel,
            enhancer=enhancer,
        )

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
            sources_by_category = analysis.get("sources_by_category", {})
            tagged = (
                {**src, "category": cat}
                for cat in ("profile", "leadership", "structure", "risk")
                for src in sources_by_category.get(cat, [])
            )
            all_sources = [
                {
                    "title": src.get("title", ""),
                    "url": src["url"],
                    "snippet": src.get("snippet", "")[:200],
                    "category": src["category"],
                }
                for src in unique_by_url(tagged)
            ]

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
        return [
            "\n\n═══ Usage Stats ═══",
            f"Queries this hour: {stats['total_requests_last_hour']}",
            "Remaining limits:",
            # The configured limits, not the defaults
            f"  • Email: {remaining['email_search']}/{limits.get('email_search', 50)}",
            f"  • Phone: {remaining['phone_search']}/{limits.get('phone_search', 50)}",
            f"  • General: {remaining['general_osint']}/{limits.get('general_osint', 100)}"
        ]
