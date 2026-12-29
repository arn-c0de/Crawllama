"""Snusbase breach source."""
from __future__ import annotations

import os

from .base import SOURCE_USER_AGENT, BreachResult, BreachSource, SourceType, guarded_query


class SnusbaseBreachSource(BreachSource):
    name = "snusbase"
    source_type = SourceType.API_KEYED
    rate_limit_delay = 1.0

    def is_configured(self) -> bool:
        return bool(os.getenv("SNUSBASE_API_KEY"))

    @guarded_query("Snusbase query")
    def _query(self, email: str) -> list[BreachResult]:
        api_key = os.getenv("SNUSBASE_API_KEY")
        if not api_key:
            return []

        url = "https://api.snusbase.com/data/search"
        headers = {
            "Authorization": f"Bearer {api_key}",
            "Content-Type": "application/json",
            "user-agent": SOURCE_USER_AGENT
        }
        payload = {"terms": [email], "types": ["email"]}
        response = self._request("post", url, headers=headers, json=payload, timeout=15)
        if response is None:
            return []

        data = response.json()
        results = data.get("results", {}) if isinstance(data, dict) else {}
        email_results = results.get("email") if isinstance(results, dict) else None

        sources = set()
        if isinstance(email_results, list):
            for item in email_results:
                if isinstance(item, dict):
                    source_name = item.get("source") or item.get("database") or "Snusbase"
                    sources.add(source_name)
        if not sources and data.get("count"):
            sources.add("Snusbase")

        return [
            BreachResult.email_hit(
                source_name,
                source="Snusbase",
                description="Email appears in Snusbase data sources.",
                is_verified=True,
            )
            for source_name in sources
        ]
