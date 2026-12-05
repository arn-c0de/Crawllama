"""Context-window usage estimate for the saved agent session.

Pure data: reads ``data/session.json`` and ``config.json`` and estimates how
much of the LLM context the conversation and last search results occupy
(~4 characters per token). Rendering lives in the dashboards.
"""
import json
from pathlib import Path
from typing import Any

from utils.tokens import rough_token_count

DEFAULT_MAX_TOKENS = 4096


def _load_max_tokens(config_file: Path) -> int:
    if not config_file.exists():
        return DEFAULT_MAX_TOKENS
    with open(config_file, encoding='utf-8') as f:
        config = json.load(f)
    return config.get("llm", {}).get("max_tokens", DEFAULT_MAX_TOKENS)


def _conversation_tokens(conversation_history: list) -> int:
    return sum(
        rough_token_count(entry.get('query', '')) + rough_token_count(entry.get('response', ''))
        for entry in conversation_history
    )


def _search_tokens(last_search_results: list) -> int:
    return sum(
        rough_token_count(result.get('title', '')) + rough_token_count(result.get('snippet', ''))
        for result in last_search_results
        if isinstance(result, dict)
    )


def estimate_context_usage(session_file: Path, config_file: Path) -> dict[str, Any] | None:
    """Return token usage figures for the saved session, or None if unavailable."""
    try:
        max_tokens = _load_max_tokens(config_file)
        if not session_file.exists():
            return None

        with open(session_file, encoding='utf-8') as f:
            session = json.load(f)

        conversation_history = session.get('conversation_history', [])
        last_search_results = session.get('last_search_results', [])

        conversation_tokens = _conversation_tokens(conversation_history)
        search_tokens = _search_tokens(last_search_results)
        total_tokens = conversation_tokens + search_tokens

        return {
            'conversation_tokens': conversation_tokens,
            'search_tokens': search_tokens,
            'total_tokens': total_tokens,
            'available_tokens': max(0, max_tokens - total_tokens),
            'max_tokens': max_tokens,
            'usage_percent': (total_tokens / max_tokens * 100) if max_tokens > 0 else 0,
            'conversation_entries': len(conversation_history),
            'search_results_count': len(last_search_results),
            'last_search_query': session.get('last_search_query', 'N/A')
        }
    except Exception:
        return None
