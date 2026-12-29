"""Conversation-context assembly for SearchAgent.

Extracted from ``agent.py`` as a delegation collaborator (same pattern as
:class:`ToolsFlow` / :class:`OSINTFlow` / :class:`ResultFlow`):
:class:`SearchAgent` holds a ``ContextBuilder(self)`` and forwards the entry
points. These methods reach back into the agent through ``self.agent``.
"""
import re
from typing import Any

from core.agent.constants import DEFAULT_MAX_SNIPPET_CHARS, DEFAULT_SESSION_MAX_RESULTS
from core.agent.result_formatting import (
    compact_search_results,
    format_result_context,
    format_search_results_with_links,
    format_source_urls,
)
from core.agent.result_selection import get_result
from core.agent.session_restore import page_matches_result
from utils.content_sanitizer import EXTERNAL_CONTENT_END as _EXTERNAL_CONTENT_END
from utils.content_sanitizer import EXTERNAL_CONTENT_START as _EXTERNAL_CONTENT_START

# Verbose link-dump sections of a crawled page, irrelevant for summarization
# (removed one kind after the other)
_SUBPAGE_DUMP_PATTERNS = tuple(
    re.compile(rf"--- {kind} Subpages.*?(?=(?:\n---|\Z))", re.IGNORECASE | re.DOTALL)
    for kind in ("Additional", "Contact")
)


class ContextBuilder:
    """Build conversation context, compact search results and prep page content."""

    def __init__(self, agent):
        self.agent = agent

    def _build_conversation_context(self) -> str:
        """
        Build context string from conversation history.

        Returns:
            Formatted conversation context
        """
        if (
            not self.agent.session.conversation_history
            and not self.agent.session.last_search_results
            and not self.agent.session.loaded_pages_cache
        ):
            return ""

        # German section labels are prompt-internal markers and kept unchanged.
        sections = []
        sections.extend(self._history_context_sections())
        sections.extend(self._search_results_context_sections())
        sections.extend(self._loaded_pages_context_sections())

        total_budget = min(self.agent.context_limit_small, self.agent.context_manager.prompt_budget)
        return self.agent.context_manager.build_prioritized_context(sections, total_budget)

    def _history_context_sections(self) -> list[dict[str, Any]]:
        """Build context sections from the conversation history (priorities 1, 3)."""
        if not self.agent.session.conversation_history:
            return []

        # P1: Last Q&A pair (most relevant for follow-ups)
        last_entry = self.agent.session.conversation_history[-1]
        sections = [{
            "label": "Last question/answer",
            "content": f"Question: {last_entry['query']}\nAnswer: {last_entry['response']}",
            "priority": 1,
        }]

        # P3: Older Q&A pairs (up to 2 previous)
        if len(self.agent.session.conversation_history) > 1:
            older_entries = self.agent.session.conversation_history[-3:-1]
            older_parts = [
                f"Question: {entry['query']}\nAnswer: {entry['response']}"
                for entry in older_entries
            ]
            sections.append({
                "label": "Earlier questions/answers",
                "content": "\n\n".join(older_parts),
                "priority": 3,
            })

        return sections

    def _search_results_context_sections(self) -> list[dict[str, Any]]:
        """Build the search results metadata section (priority 2)."""
        content = format_result_context(self.agent.session.last_search_results)
        if not content:
            return []
        return [{"label": "Search results", "content": content, "priority": 2}]

    def _loaded_pages_context_sections(self) -> list[dict[str, Any]]:
        """Build one context section per loaded page (priority 4)."""
        sections = []
        session = self.agent.session
        pages = session.loaded_pages_cache
        for num in sorted(n for n in pages if isinstance(n, int)):
            page_data = pages[num]
            if not page_matches_result(page_data, get_result(session.last_search_results, num)):
                continue
            content = (
                f"Title: {page_data.get('title', '')}\n"
                f"URL: {page_data.get('url', '')}\n"
                f"Content:\n{page_data.get('content', '')}"
            )
            sections.append({
                "label": f"Loaded page [{num}]",
                "content": content,
                "priority": 4,
            })
        return sections

    def _append_source_urls(self) -> str:
        return format_source_urls(self.agent.session.last_search_results)

    def _format_search_results_with_links(self, results: list) -> str:
        return format_search_results_with_links(results)

    def _compact_search_results(
        self,
        results: list,
        max_results: int = DEFAULT_SESSION_MAX_RESULTS,
        max_snippet_chars: int = DEFAULT_MAX_SNIPPET_CHARS,
    ) -> list:
        return compact_search_results(results, max_results, max_snippet_chars)

    def _prepare_page_content_for_analysis(self, content: str, max_tokens: int = 600) -> str:
        """
        Normalize crawled page content for LLM analysis.

        Drops noisy subpage dumps to reduce hallucinations and prompt bloat, but
        PRESERVES the [EXTERNAL_WEB_CONTENT_*] trust-boundary markers so the model
        can still tell untrusted page data from its instructions. Stripping them
        (as before) defeated the prompt-injection sanitizer. Any pre-existing
        markers are removed first so the result is wrapped exactly once.
        """
        if not content:
            return ""

        cleaned = str(content)
        cleaned = cleaned.replace(_EXTERNAL_CONTENT_START, "")
        cleaned = cleaned.replace(_EXTERNAL_CONTENT_END, "")

        # Drop verbose link dump sections that are usually irrelevant for semantic summarization
        for pattern in _SUBPAGE_DUMP_PATTERNS:
            cleaned = pattern.sub("", cleaned)

        cleaned = re.sub(r"\n{3,}", "\n\n", cleaned).strip()
        cleaned = self.agent.context_manager.truncate(cleaned, max_tokens=max_tokens)
        if not cleaned:
            return ""
        # Re-wrap exactly once so the untrusted-data boundary reaches the LLM.
        return f"{_EXTERNAL_CONTENT_START}\n{cleaned}\n{_EXTERNAL_CONTENT_END}"

