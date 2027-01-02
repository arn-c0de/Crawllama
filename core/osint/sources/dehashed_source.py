"""DeHashed breach source."""
from __future__ import annotations

import os
import re
from urllib.parse import quote

from utils.patterns import HTML_PARSER

from .base import BreachResult, BreachSource, SourceType, guarded_query


class DeHashedBreachSource(BreachSource):
    name = "dehashed"
    source_type = SourceType.WEB_SCRAPE
    rate_limit_delay = 1.0

    def is_configured(self) -> bool:
        if os.getenv("DEHASHED_API_KEY"):
            return True
        try:
            import bs4  # noqa: F401
            return True
        except Exception:
            return False

    def _query(self, email: str) -> list[BreachResult]:
        api_key = os.getenv("DEHASHED_API_KEY")
        username = os.getenv("DEHASHED_USERNAME")
        if api_key and username:
            return self._query_api(email, username, api_key)
        return self._query_free(email)

    @guarded_query("DeHashed API query")
    def _query_api(self, email: str, username: str, api_key: str) -> list[BreachResult]:
        # URL-encode the email inside the DeHashed query expression.
        url = f"https://api.dehashed.com/search?query=email:{quote(email, safe='')}"
        response = self._request("get", url, auth=(username, api_key), timeout=15)
        if response is None:
            return []

        entries = response.json().get("entries", [])
        return [
            BreachResult.email_hit(
                entry.get("database_name", "DeHashed"),
                source="DeHashed",
                description="Email appears in DeHashed database (API access).",
                breach_date=entry.get("date", "Unknown"),
                is_verified=True,
            )
            for entry in (entries or [])[:20]
        ]

    @guarded_query("DeHashed free query")
    def _query_free(self, email: str) -> list[BreachResult]:
        try:
            from bs4 import BeautifulSoup
        except Exception:
            return []

        url = f"https://www.dehashed.com/search?query={quote(email, safe='')}"
        headers = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)"}
        response = self._request("get", url, headers=headers, timeout=10)
        if response is None:
            return []

        soup = BeautifulSoup(response.text, HTML_PARSER)
        results_text = response.text.lower()
        results_match = re.search(r"(\d+)\s+results?\s+found", results_text)

        # Only an explicit, positive count is a hit: "0 results found" and
        # "No results found" both mean the address is not in the index.
        if not results_match or int(results_match.group(1)) == 0:
            return []

        result_count = results_match.group(1)
        metadata: dict[str, object] = {"requires_login": True}
        if soup.find_all(string=re.compile(r"password", re.IGNORECASE)):
            metadata["has_password_data"] = True

        return [
            BreachResult.email_hit(
                "DeHashed",
                source="DeHashed",
                title=f"DeHashed search results ({result_count})",
                description=(
                    f"Email appears in DeHashed database ({result_count} entries). "
                    "Login required for full details."
                ),
                metadata=metadata,
            )
        ]
