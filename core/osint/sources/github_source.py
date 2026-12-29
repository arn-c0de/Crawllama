"""GitHub leak source."""
from __future__ import annotations

import os

from .base import SOURCE_USER_AGENT, BreachResult, BreachSource, SourceType, guarded_query


class GitHubLeakSource(BreachSource):
    name = "github"
    source_type = SourceType.API_KEYED
    rate_limit_delay = 2.0

    def is_configured(self) -> bool:
        return bool(os.getenv("GITHUB_TOKEN"))

    @guarded_query("GitHub leak query")
    def _query(self, email: str) -> list[BreachResult]:
        token = os.getenv("GITHUB_TOKEN")
        if not token:
            return []

        headers = {
            "Authorization": f"Bearer {token}",
            "Accept": "application/vnd.github+json",
            "user-agent": SOURCE_USER_AGENT
        }
        # Pass the query via params= so requests URL-encodes it; interpolating
        # the raw email into the URL would allow query-parameter injection
        # (e.g. an email containing '&', '#' or '?').
        response = self._request(
            "get",
            "https://api.github.com/search/code",
            headers=headers,
            params={"q": f'"{email}" in:file'},
            timeout=15,
        )
        if response is None:
            return []

        data = response.json()
        total = data.get("total_count", 0)
        items = data.get("items", [])
        if total == 0 or not items:
            return []

        descriptions = []
        for item in items[:5]:
            repo = item.get("repository", {}).get("full_name")
            path = item.get("path")
            if repo and path:
                descriptions.append(f"{repo}:{path}")

        return [
            BreachResult.email_hit(
                "GitHub",
                source="GitHub",
                title="GitHub code search findings",
                description=(
                    f"Email found in {total} GitHub code search result(s). "
                    "Review repositories for accidental exposure."
                ),
                metadata={"examples": descriptions} if descriptions else {},
            )
        ]
