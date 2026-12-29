"""IntelX breach source."""
from __future__ import annotations

from .base import SOURCE_USER_AGENT, BreachResult, BreachSource, SourceType, guarded_query


class IntelXBreachSource(BreachSource):
    name = "intelx"
    source_type = SourceType.API_FREE
    rate_limit_delay = 1.0

    def is_configured(self) -> bool:
        return True

    @guarded_query("IntelX query")
    def _query(self, email: str) -> list[BreachResult]:
        url = "https://2.intelx.io/phonebook/search"
        headers = {"user-agent": SOURCE_USER_AGENT}
        # Pass the email via params so it is URL-encoded (prevents query
        # parameter injection from crafted addresses).
        response = self._request("get", url, headers=headers, params={"k": email}, timeout=10)
        if response is None:
            return []

        selectors = response.json().get("selectors") or []
        if not selectors:
            return []

        count = len(selectors)
        return [
            BreachResult.email_hit(
                "IntelligenceX",
                source="IntelX",
                title=f"Found {count} references",
                breach_date="Various",
                description=(
                    f"Email found in {count} indexed source(s) on Intelligence X. "
                    "This includes pastes, leaks, and public databases."
                ),
            )
        ]
