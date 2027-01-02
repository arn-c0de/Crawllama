"""Advanced-operator web search (site:, inurl:, ...) and AI query suggestions.

Mixed into :class:`core.agent.osint_flow.OSINTFlow`; expects ``self.agent``.
"""
import logging

from core.agent.result_formatting import store_search_results
from core.agent.session import AgentHost

logger = logging.getLogger("crawllama")

# Parsed-query attribute -> label, in report order
_PARSED_FIELD_LABELS = (
    ("site", "Site"),
    ("inurl", "In URL"),
    ("intext", "In Text"),
    ("intitle", "In Title"),
    ("filetype", "File Type"),
    ("country", "Country"),
    ("lang", "Language"),
    ("region", "Region"),
)


class SearchOSINTMixin:
    agent: AgentHost  # set by OSINTFlow.__init__

    def _process_advanced_search(self, parser, parsed, query: str) -> list:
        response_parts = ["\n═══ Advanced Search Query ═══\n"]
        response_parts.append(f"**Original:** {query}")
        response_parts.append("**Parsed:**")

        for attr, label in _PARSED_FIELD_LABELS:
            value = getattr(parsed, attr)
            if value:
                response_parts.append(f"  • {label}: {value}")
        if parsed.exclude:
            response_parts.append(f"  • Exclude: {', '.join(parsed.exclude)}")

        search_query = parser.build_search_query(parsed)
        response_parts.append(f"\n**Optimized Search Query:**\n`{search_query}`")

        response_parts.extend(self._execute_osint_search(search_query, parsed))

        return response_parts

    def _execute_osint_search(self, search_query: str, parsed) -> list:
        from tools.search_options import search_options
        from tools.search_ranking import resolve_region_from_preferences
        from tools.web_search import search_with_fallback

        response_parts = []
        osint_config = self.agent.config.get("osint", {})
        options = search_options(self.agent.config, osint=True)
        options["region"] = resolve_region_from_preferences(
            default_region=options["region"],
            region=getattr(parsed, "region", None),
            country=getattr(parsed, "country", None),
            lang=getattr(parsed, "lang", None),
        )

        results = search_with_fallback(search_query, **options)
        context_results = store_search_results(self.agent.session, results, search_query, osint_config)
        if context_results:
            response_parts.append("\n**Search Results:**")
            for i, result in enumerate(context_results, 1):
                response_parts.append(f"\n[{i}] **{result.get('title', 'No Title')}**")
                response_parts.append(f"    {result.get('url', '')}")
                if result.get('snippet'):
                    response_parts.append(f"    {result.get('snippet', '')[:200]}...")

        return response_parts

    def _generate_ai_suggestions(self, enhancer, query: str) -> list:
        response_parts = []
        try:
            entity_type = enhancer.identify_entity_type(query)
            response_parts.append("\n═══ AI Analysis ═══\n")
            response_parts.append(f"**Entity Type:** {entity_type}")

            variations = enhancer.generate_variations(query, max_variations=3)
            if variations:
                response_parts.append("\n**Alternative Queries:**")
                response_parts.extend(f"  • {var}" for var in variations)
        except Exception as e:
            logger.debug(f"AI suggestions skipped: {e}")

        return response_parts
