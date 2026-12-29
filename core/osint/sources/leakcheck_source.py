"""LeakCheck breach source."""
from __future__ import annotations

import os
from urllib.parse import quote

from .base import SOURCE_USER_AGENT, BreachResult, BreachSource, SourceType, guarded_query


class LeakCheckBreachSource(BreachSource):
    name = "leakcheck"
    source_type = SourceType.API_FREE
    rate_limit_delay = 1.0

    def is_configured(self) -> bool:
        return True

    def _query(self, email: str) -> list[BreachResult]:
        breaches: list[BreachResult] = []
        breaches.extend(self._query_public(email))

        api_key = os.getenv("LEAKCHECK_API_KEY")
        if api_key:
            breaches.extend(self._query_authenticated(email, api_key))

        return breaches

    @guarded_query("LeakCheck public query")
    def _query_public(self, email: str) -> list[BreachResult]:
        url = "https://leakcheck.io/api/public"
        headers = {"user-agent": SOURCE_USER_AGENT}
        # URL-encode the email via params to prevent query injection.
        response = self._request("get", url, headers=headers, params={"check": email}, timeout=10)
        if response is None:
            return []

        data = response.json()
        if not data.get("success") and not data.get("found"):
            # The public API answers a clean address with
            # {"success": false, "error": "Not found"}; any other error
            # (rate limit, invalid request) means it did not answer.
            error = str(data.get("error") or "")
            if "not found" not in error.lower():
                self._record_failure(f"LeakCheck error: {error or 'unsuccessful response'}")
            return []

        breaches: list[BreachResult] = []
        fields = data.get("fields", ["Email addresses"])
        for source in data.get("sources") or []:
            name = source.get("name", "Unknown")
            breaches.append(
                BreachResult.email_hit(
                    name,
                    source="LeakCheck",
                    breach_date=source.get("date", "Unknown"),
                    description=(
                        f"Data breach from {name} detected by LeakCheck.io. "
                        f"Leaked fields: {', '.join(fields[:5])}"
                    ),
                    data_classes=fields,
                    is_verified=True,
                )
            )
        return breaches

    @guarded_query("LeakCheck authenticated query")
    def _query_authenticated(self, email: str, api_key: str) -> list[BreachResult]:
        # Encode the email as a single path segment (no '/' or other
        # reserved characters can break out of the path).
        url = f"https://leakcheck.io/api/v2/query/{quote(email, safe='')}"
        headers = {"X-API-Key": api_key, "user-agent": SOURCE_USER_AGENT}
        response = self._request("get", url, headers=headers, timeout=10)
        if response is None:
            return []

        breaches: list[BreachResult] = []
        for result in response.json().get("result", []):
            source_name = result.get("source", "Unknown")
            metadata = {}
            password = result.get("password")
            if password:
                metadata["password_hint"] = password[0] + "*" * min(len(password) - 1, 8)
                metadata["password_length"] = len(password)
            if result.get("hash"):
                metadata["password_hash"] = str(result.get("hash"))[:12] + "..."

            breaches.append(
                BreachResult.email_hit(
                    source_name,
                    source="LeakCheck",
                    breach_date=result.get("date", "Unknown"),
                    description=f"Email found in LeakCheck source {source_name}.",
                    is_verified=True,
                    metadata=metadata,
                )
            )
        return breaches
