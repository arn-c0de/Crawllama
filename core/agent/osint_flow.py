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
from core.agent.session import AgentHost
from core.memory_store import get_memory_store
from core.robustness import safe_execute
from utils.validators import sanitize_for_logging

logger = logging.getLogger("crawllama")

_COMPLIANCE_INIT_FAILED = "⚠️ OSINT compliance could not be initialized."


@dataclass(frozen=True)
class OSINTComponents:
    """Required collaborators. Optional analyzers are created after compliance checks."""

    parser: Any
    compliance: Any


# Parsed field, optional class and handler in report order.
_ENTITY_HANDLERS = (
    ("email", "EmailIntelligence", "_process_email_intelligence"),
    ("phone", "PhoneIntelligence", "_process_phone_intelligence"),
    ("domain", "DomainIntelligence", "_process_domain_intelligence"),
    ("ip", "IPIntelligence", "_process_ip_intelligence"),
    ("username", "SocialIntelligence", "_process_username_intelligence"),
)
_ADVANCED_SEARCH_FIELDS = ("site", "inurl", "intext", "intitle", "filetype")

OSINT_DISABLED = "OSINT lookups are disabled in the configuration (osint.enabled)."


class OSINTFlow(EmailOSINTMixin, PhoneOSINTMixin, EntityOSINTMixin, SearchOSINTMixin):
    """OSINT query orchestration; per-entity processing lives in the mixins."""

    def __init__(self, agent: AgentHost):
        self.agent = agent

    def _enabled(self) -> bool:
        """False only if the config switches OSINT off (``osint.enabled: false``)."""
        config = getattr(self.agent, "config", None)
        section = config.get("osint") if isinstance(config, dict) else None
        return not (isinstance(section, dict) and section.get("enabled") is False)

    def handle_osint_query(self, query: str) -> str:
        """
        Handle OSINT query with operators.
        Refactored: Main orchestrator method.
        """
        if not self._enabled():
            return OSINT_DISABLED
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
        if any(getattr(parsed, field, None) for field in ("company_history", "archive_coverage")):
            report = self._company_history_report(parsed, query)
            return "\n".join([report, *self._append_usage_stats(components.compliance)])
        response_parts = []

        has_entity = False
        for field, component, handler_name in _ENTITY_HANDLERS:
            value = getattr(parsed, field)
            if not value:
                continue
            has_entity = True
            intel = self._optional_component(component)
            if intel is not None:
                for target in self._targets(parsed, field):
                    with telemetry.tool_span(f"osint.{field}", query):
                        parts = getattr(self, handler_name)(target, intel)
                    response_parts.extend(parts)

        if parsed.forget_type:
            response_parts.extend(process_forget_command(parsed.forget_type, parsed.forget_value))

        if any(getattr(parsed, field) for field in _ADVANCED_SEARCH_FIELDS):
            with telemetry.tool_span("osint.advanced_search", query):
                search_parts = self._process_advanced_search(components.parser, parsed, query)
            response_parts.extend(search_parts)

        if not has_entity and not parsed.forget_type:
            enhancer = self._optional_component("QueryEnhancer", self.agent.llm, log_error=False)
            if enhancer is not None:
                response_parts.extend(self._generate_ai_suggestions(enhancer, query))

        if not response_parts:
            response_parts.append("No OSINT operators detected or processed.")

        response_parts.extend(self._append_usage_stats(components.compliance))

        return "\n".join(response_parts)

    def handle_company_query(self, query: str) -> str:
        """Handle company-intelligence query without explicit OSINT operators."""
        if not self._enabled():
            return OSINT_DISABLED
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
        sources = company_intel.report_sources(analysis)
        report = company_intel.format_report(analysis, sources=sources)

        if not analysis.get("error"):
            self._save_company_session(analysis, sources)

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

    def _company_history_report(self, parsed, query: str) -> str:
        """Report of ``company-history:`` or ``archive-coverage:``; ``domain:`` names the website."""
        history = self._history_component()
        if history is None:
            return "⚠️ Company history could not be initialized."
        with telemetry.tool_span("osint.company_history", query):
            if parsed.company_history:
                return history.format_report(history.analyze(
                    parsed.company_history, parsed.domain, parsed.year_from, parsed.year_to,
                ))
            return history.format_coverage(history.list_coverage(parsed.archive_coverage, parsed.domain))

    def company_history(
        self, company_name: str, domain: str | None = None, *,
        from_year: int | None = None, to_year: int | None = None, coverage: bool = False,
    ) -> dict:
        """Structured archive lookup for the API. A refusal or failure is in ``error``."""
        if not getattr(self.agent, "enable_web", True):
            return {"error": "This lookup requires search tools, which are disabled."}
        if not self._enabled():
            return {"error": OSINT_DISABLED}
        from core.osint import OSINTCompliance

        compliance = self._init_compliance(OSINTCompliance)
        if not compliance:
            return {"error": _COMPLIANCE_INIT_FAILED}
        refusal = self._check_osint_compliance(compliance, company_name)
        if refusal:
            return {"error": refusal}
        history = self._history_component()
        if history is None:
            return {"error": "Company history could not be initialized."}
        with telemetry.tool_span("osint.company_history", company_name):
            if coverage:
                data = history.list_coverage(company_name, domain)
                return {**data, "report": history.format_coverage(data)}
            data = history.analyze(company_name, domain, from_year, to_year)
            return {**data, "report": history.format_report(data)}

    def _history_component(self):
        from core import osint

        return safe_execute(
            lambda: osint.CompanyHistoryIntelligence(self.agent.config, cache=getattr(self.agent, "cache", None)),
            default=None, log_error=True,
        )[1]

    def _init_compliance(self, compliance_cls):
        """The compliance checker for the agent's config, or None if it cannot be built."""
        return safe_execute(compliance_cls, config=self.agent.config, default=None, log_error=True)[1]

    def _initialize_osint_components(self) -> "OSINTComponents | str":
        """Build the OSINT collaborators, or return the error message to show."""
        try:
            from core.osint import OSINTCompliance, OSINTQueryParser
        except ImportError as e:
            logger.error(f"Failed to import OSINT modules: {e}")
            return "⚠️ OSINT features are not available. Modules missing."

        success, parser = safe_execute(OSINTQueryParser, default=None, log_error=True)
        if not success or not parser:
            return "⚠️ OSINT Parser could not be initialized."

        compliance = self._init_compliance(OSINTCompliance)
        if not compliance:
            return _COMPLIANCE_INIT_FAILED

        return OSINTComponents(parser, compliance)

    @staticmethod
    def _optional_component(name: str, *args, log_error: bool = True):
        """Isolate failures of optional imports as well as constructors."""
        from core import osint

        return safe_execute(lambda: getattr(osint, name)(*args), default=None, log_error=log_error)[1]

    @staticmethod
    def _targets(parsed, field: str) -> list[str]:
        """All distinct values of an operator: "email:a@x.de, b@y.de" names two."""
        listed = getattr(parsed, f"{field}s", None)
        values = listed if isinstance(listed, list) and listed else [getattr(parsed, field)]
        return list(dict.fromkeys(values))

    @staticmethod
    def _osint_query_types(parsed) -> list[str]:
        """Compliance query types (rate-limit buckets) a parsed query uses."""
        types = []
        if getattr(parsed, "email", None):
            types.extend(["email_search"] * len(OSINTFlow._targets(parsed, "email")))
        if getattr(parsed, "phone", None):
            types.extend(["phone_search"] * len(OSINTFlow._targets(parsed, "phone")))
        general_fields = ("domain", "ip", "username", "site", "inurl", "intext", "intitle", "filetype", "forget_type")
        if not types or any(getattr(parsed, field, None) for field in general_fields):
            # One slot for the query and one for every further value of a list
            further = sum(
                len(OSINTFlow._targets(parsed, field)) - 1
                for field in ("domain", "ip", "username") if getattr(parsed, field, None)
            )
            types.extend(["general_osint"] * (1 + further))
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

    def _save_company_session(self, analysis: dict, sources: list[dict]) -> None:
        """Store company intelligence results in the agent's session state."""
        try:
            all_sources = [
                {
                    "title": src.get("title", ""),
                    "url": src["url"],
                    "snippet": src.get("snippet", "")[:200],
                    "category": src["category"],
                }
                for src in sources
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
