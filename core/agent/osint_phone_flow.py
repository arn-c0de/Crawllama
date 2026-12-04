"""Phone OSINT: number analysis, query suggestions and web mentions.

Mixed into :class:`core.agent.osint_flow.OSINTFlow`; expects ``self.agent``.
"""
import logging

from core.osint.formatting import format_phone_intelligence
from core.robustness import safe_execute
from utils.secure_hash import pii_log_id

logger = logging.getLogger("crawllama")


class PhoneOSINTMixin:
    def _sanitize_phone_for_logging(self, phone: str) -> str:
        return pii_log_id(phone, "phone")

    def _process_phone_intelligence(self, phone: str, phone_intel) -> list:
        logger.info(f"Processing phone intelligence: {self._sanitize_phone_for_logging(phone)}")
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

            online_parts = self._search_phone_online(phone_result)
            response_parts.extend(online_parts)

        return response_parts

    def _generate_phone_ai_suggestions(self, phone_result: dict) -> list:
        queries = []

        country = phone_result.get('country', '')
        phone_type = phone_result.get('type', 'unknown')
        carrier = phone_result.get('carrier', '')
        formatted = phone_result.get('formatted', '')

        type_map = {
            'fixed_line': 'landline',
            'mobile': 'mobile',
            'fixed_line_or_mobile': 'phone',
            'toll_free': 'toll-free number',
            'voip': 'VoIP number'
        }
        type_text = type_map.get(phone_type, 'phone number')

        if country and formatted:
            queries.append(f"{country} {type_text} {formatted}")

        if carrier and formatted:
            queries.append(f"{carrier} {formatted}")

        if phone_result.get('variations'):
            for var in phone_result.get('variations', [])[:2]:
                if var != phone_result.get('input', '') and var != formatted:
                    queries.append(f'"{var}" contact')
                    break

        queries = list(dict.fromkeys(queries))[:3]
        return queries

    def _search_phone_online(self, phone_result: dict) -> list:
        from tools.web_search import web_search

        response_parts = ["\n═══ Online Search Results ═══\n"]
        sanitized_phone = self._sanitize_phone_for_logging(phone_result.get('input', ''))
        logger.info(f"Searching web for phone: {sanitized_phone}")

        search_config = self.agent.config.get("search", {})
        osint_config = self.agent.config.get("osint", {})
        safesearch = osint_config.get("safesearch", "strict")
        search_queries = [f'"{var}"' for var in phone_result.get('variations', [])[:3]]

        all_results = []
        for search_query in search_queries:
            success, results = safe_execute(
                web_search,
                search_query,
                max_results=3,
                region=search_config.get("region", "de-de"),
                safesearch=safesearch,
                default=[],
                log_error=False
            )
            if success and results:
                all_results.extend(results)

        unique_results = self._deduplicate_results(all_results)

        if unique_results:
            self.agent.session.last_search_results = unique_results
            self.agent.session.last_search_query = f'phone:{phone_result.get("input", "")}'
            logger.info(f"Stored {len(unique_results)} phone search results in session state")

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
            response_parts.append("This phone number may be private or not publicly listed.")

        return response_parts

    def _deduplicate_results(self, results: list) -> list:
        seen_urls = set()
        unique_results = []
        for result in results:
            url = result.get('url', '')
            if url and url not in seen_urls:
                seen_urls.add(url)
                unique_results.append(result)
        return unique_results
