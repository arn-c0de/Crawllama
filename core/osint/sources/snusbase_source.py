"""Snusbase breach source."""
from __future__ import annotations

import logging
import os
import time

import requests

from .base import SOURCE_USER_AGENT, BreachResult, BreachSource, SourceType

logger = logging.getLogger("crawllama")


class SnusbaseBreachSource(BreachSource):
    name = "snusbase"
    source_type = SourceType.API_KEYED
    rate_limit_delay = 1.0

    def is_configured(self) -> bool:
        return bool(os.getenv("SNUSBASE_API_KEY"))

    def _query(self, email: str) -> list[BreachResult]:
        api_key = os.getenv("SNUSBASE_API_KEY")
        if not api_key:
            return []

        try:
            url = "https://api.snusbase.com/data/search"
            headers = {
                "Authorization": f"Bearer {api_key}",
                "Content-Type": "application/json",
                "user-agent": SOURCE_USER_AGENT
            }
            payload = {"terms": [email], "types": ["email"]}
            response = requests.post(url, headers=headers, json=payload, timeout=15)
            time.sleep(self.rate_limit_delay)

            if not self._response_ok(response):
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

            breaches: list[BreachResult] = []
            for source_name in sources:
                breaches.append(
                    BreachResult(
                        name=source_name,
                        title=source_name,
                        breach_date="Unknown",
                        description="Email appears in Snusbase data sources.",
                        data_classes=["Email addresses"],
                        is_verified=True,
                        is_sensitive=True,
                        source="Snusbase"
                    )
                )
            return breaches
        except Exception as exc:
            self._record_failure(exc)
            logger.debug(f"Snusbase query failed: {exc}")
            return []
