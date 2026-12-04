"""Advanced-operator web search (site:, inurl:, ...) and AI query suggestions.

Mixed into :class:`core.agent.osint_flow.OSINTFlow`; expects ``self.agent``.
"""
import logging

logger = logging.getLogger("crawllama")


class SearchOSINTMixin:
    def _process_advanced_search(self, parser, parsed, query: str) -> list:
        response_parts = ["\n═══ Advanced Search Query ═══\n"]
        response_parts.append(f"**Original:** {query}")
        response_parts.append("**Parsed:**")

        if parsed.site:
            response_parts.append(f"  • Site: {parsed.site}")
        if parsed.inurl:
            response_parts.append(f"  • In URL: {parsed.inurl}")
        if parsed.intext:
            response_parts.append(f"  • In Text: {parsed.intext}")
        if parsed.intitle:
            response_parts.append(f"  • In Title: {parsed.intitle}")
        if parsed.filetype:
            response_parts.append(f"  • File Type: {parsed.filetype}")
        if parsed.country:
            response_parts.append(f"  • Country: {parsed.country}")
        if parsed.lang:
            response_parts.append(f"  • Language: {parsed.lang}")
        if parsed.region:
            response_parts.append(f"  • Region: {parsed.region}")
        if parsed.exclude:
            response_parts.append(f"  • Exclude: {', '.join(parsed.exclude)}")

        search_query = parser.build_search_query(parsed)
        response_parts.append(f"\n**Optimized Search Query:**\n`{search_query}`")

        search_results_parts = self._execute_osint_search(search_query, parsed)
        response_parts.extend(search_results_parts)

        return response_parts

    def _execute_osint_search(self, search_query: str, parsed) -> list:
        from tools.search_ranking import resolve_region_from_preferences
        from tools.web_search import search_with_fallback

        response_parts = []
        osint_config = self.agent.config.get("osint", {})
        search_config = self.agent.config.get("search", {})
        max_results = osint_config.get("max_results", 25)
        default_region = search_config.get("region", "de-de")
        safesearch = osint_config.get("safesearch", "strict")
        ranking_profile = osint_config.get(
            "ranking_profile",
            search_config.get("ranking_profile", "osint")
        )
        session_max_results = osint_config.get("session_max_results", 8)
        context_max_results = osint_config.get("context_max_results", 6)
        max_snippet_chars = osint_config.get("max_snippet_chars", 220)
        region = resolve_region_from_preferences(
            default_region=default_region,
            region=getattr(parsed, "region", None),
            country=getattr(parsed, "country", None),
            lang=getattr(parsed, "lang", None),
        )

        logger.info(
            f"Executing OSINT search: {search_query} (max_results={max_results}, region={region}, safesearch={safesearch})"
        )
        results = search_with_fallback(
            search_query,
            max_results=max_results,
            region=region,
            safesearch=safesearch,
            ranking_profile=ranking_profile,
        )

        if results:
            context_results = self.agent._store_compact_search_results(
                results,
                search_query,
                session_max_results=session_max_results,
                context_max_results=context_max_results,
                max_snippet_chars=max_snippet_chars,
                label="OSINT search",
            )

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
                for var in variations:
                    response_parts.append(f"  • {var}")
        except Exception as e:
            logger.debug(f"AI suggestions skipped: {e}")

        return response_parts
