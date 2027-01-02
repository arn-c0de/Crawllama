"""Phone OSINT: number analysis, query suggestions and web mentions.

Mixed into :class:`core.agent.osint_flow.OSINTFlow`; expects ``self.agent``.
"""
import logging

from core.agent.session import AgentHost
from core.osint.formatting import format_phone_intelligence
from core.robustness import safe_execute
from tools.search_options import MAX_PARALLEL_SEARCHES, search_options
from utils.parallel_search import parallel_map
from utils.patterns import unique_by_url
from utils.secure_hash import pii_log_id

logger = logging.getLogger("crawllama")

# phonenumbers line type -> wording used in suggested search queries
_PHONE_TYPE_LABELS = {
    'fixed_line': 'landline',
    'mobile': 'mobile',
    'fixed_line_or_mobile': 'phone',
    'toll_free': 'toll-free number',
    'voip': 'VoIP number',
}


class PhoneOSINTMixin:
    agent: AgentHost  # set by OSINTFlow.__init__

    def _process_phone_intelligence(self, phone: str, phone_intel) -> list:
        logger.info(f"Processing phone intelligence: {pii_log_id(phone, 'phone')}")
        success, phone_result = safe_execute(phone_intel.analyze_phone, phone, default=None, log_error=True)
        if not success or not isinstance(phone_result, dict):
            # A failed phone lookup must not abort the other OSINT sections
            return ["⚠️ Phone analysis failed."]

        response_parts = format_phone_intelligence(phone_result)

        if phone_result.get('valid'):
            ai_queries = self._generate_phone_ai_suggestions(phone_result)
            if ai_queries:
                response_parts.append("\n═══ AI Analysis ═══\n")
                response_parts.append("**Entity Type:** phone")
                response_parts.append("\n**Alternative Queries:**")
                for query in ai_queries:
                    response_parts.append(f"  • {query}")

            response_parts.extend(self._search_phone_online(phone_result))

        return response_parts

    def _generate_phone_ai_suggestions(self, phone_result: dict) -> list:
        queries = []

        country = phone_result.get('country', '')
        phone_type = phone_result.get('type', 'unknown')
        carrier = phone_result.get('carrier', '')
        formatted = phone_result.get('formatted', '')

        type_text = _PHONE_TYPE_LABELS.get(phone_type, 'phone number')

        if country and formatted:
            queries.append(f"{country} {type_text} {formatted}")

        if carrier and formatted:
            queries.append(f"{carrier} {formatted}")

        for var in (phone_result.get('variations') or [])[:3]:
            if var != phone_result.get('input', '') and var != formatted:
                queries.append(f'"{var}" contact')
                break

        return list(dict.fromkeys(queries))[:3]

    def _search_phone_online(self, phone_result: dict) -> list:
        from tools.web_search import web_search

        response_parts = ["\n═══ Online Search Results ═══\n"]
        sanitized_phone = pii_log_id(phone_result.get('input', ''), "phone")
        logger.info(f"Searching web for phone: {sanitized_phone}")

        options = search_options(self.agent.config, osint=True)
        # Never forward a phone number to a fallback provider.
        if "duckduckgo" not in options["providers"]:
            return []
        search_queries = [f'"{var}"' for var in phone_result.get('variations', [])[:3]]

        def search(search_query: str) -> list:
            success, results = safe_execute(
                web_search,
                search_query,
                max_results=3,
                region=options["region"],
                safesearch=options["safesearch"],
                timeout=options["timeout"],
                default=[],
                log_error=False
            )
            return results if success and results else []

        replies = parallel_map(search, search_queries, max_workers=MAX_PARALLEL_SEARCHES)
        all_results = [result for results in replies for result in results]

        unique_results = list(unique_by_url(all_results))
        if search_queries:
            self.agent.session.set_search_results(unique_results, f'phone:{phone_result.get("input", "")}')

        if unique_results:
            response_parts.append(f"**Found {len(unique_results)} mentions online:**\n")
            for i, result in enumerate(unique_results[:10], 1):
                response_parts.append(f"[{i}] **{result.get('title', 'No Title')}**")
                response_parts.append(f"    URL: {result.get('url', '')}")
                if result.get('snippet'):
                    snippet = result.get('snippet', '')[:250]
                    response_parts.append(f"    {snippet}...")
                response_parts.append("")
        else:
            response_parts.append("**No public mentions found.**")
            response_parts.append(
                "The number may not be publicly listed, or the search engine refused the request."
            )

        return response_parts
