"""Estimate saved conversation and result sizes against the agent's prompt budget."""
from pathlib import Path
from typing import Any

from core.model_registry import default_model_for
from core.prompt_budget import compute_token_budgets
from utils.config_file import read_config_snapshot
from utils.private_files import FileRevision, file_revision, read_private_json
from utils.tokens import rough_token_count


def _prompt_capacity(config: dict) -> int:
    llm = config.get("llm", config)
    provider = llm.get("provider", "ollama")
    model = llm.get("model") or default_model_for(provider)
    window, _, reserve = compute_token_budgets(llm, provider, model)
    return max(0, window - reserve)


def _estimate(session: dict, capacity: int) -> dict[str, Any]:
    history = session.get("conversation_history", [])
    results = session.get("last_search_results", [])

    def count(rows: list, fields: tuple[str, ...]) -> int:
        return sum(
            rough_token_count(text)
            for row in rows if isinstance(row, dict)
            for field in fields if isinstance(text := row.get(field), str)
        )

    conversation = count(history, ("query", "response"))
    search = count(results, ("title", "snippet"))
    total = conversation + search
    return {
        "conversation_tokens": conversation,
        "search_tokens": search,
        "total_tokens": total,
        "available_tokens": max(0, capacity - total),
        "max_tokens": capacity,
        "usage_percent": total / capacity * 100 if capacity else 0,
        "conversation_entries": len(history),
        "search_results_count": len(results),
        "last_search_query": session.get("last_search_query", "N/A"),
    }


class ContextUsageReader:
    """Keep only the estimate and file identities between dashboard updates."""

    def __init__(self, config_file: Path, session_file: Path | None = None):
        self.config_file = config_file
        self._override = session_file
        self._session_file: Path | None = None
        self._config_revision: FileRevision | None = None
        self._session_revision: FileRevision | None = None
        self._capacity = 0
        self._usage: dict | None = None

    def read(self) -> dict | None:
        try:
            revision = file_revision(self.config_file)
            if self._session_file is None or self._config_revision != revision:
                config: dict[str, Any] = {}
                if revision is not None:
                    config, revision = read_config_snapshot(self.config_file)
                self._capacity = _prompt_capacity(config)
                self._session_file = self._override or self.config_file.parent / config.get(
                    "paths", {}
                ).get("session_file", "data/session.json")
                self._config_revision = revision
                self._session_revision = None

            revision = file_revision(self._session_file)
            if revision is None:
                self._usage = None
                self._session_revision = None
            elif revision != self._session_revision:
                session, revision = read_private_json(self._session_file)
                if not isinstance(session, dict):
                    raise TypeError("Session file does not hold a JSON object")
                self._usage = _estimate(session, self._capacity)
                self._session_revision = revision
            return self._usage.copy() if self._usage else None
        except (OSError, ValueError, TypeError, AttributeError, RecursionError, OverflowError):
            return None


def estimate_context_usage(session_file: Path, config_file: Path) -> dict[str, Any] | None:
    """One-off estimate for an explicit session, or None when unavailable."""
    return ContextUsageReader(config_file, session_file).read()
