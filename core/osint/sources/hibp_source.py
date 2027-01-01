"""Have I Been Pwned breach source."""
from __future__ import annotations

import logging
import os
import time
import urllib.parse

import requests

from utils.http_response import request_provider

from .base import SOURCE_USER_AGENT, BreachResult, BreachSource, SourceHealth, SourceType

logger = logging.getLogger("crawllama")

_HIBP_API = "https://haveibeenpwned.com/api/v3"


class HIBPBreachSource(BreachSource):
    name = "hibp"
    source_type = SourceType.API_KEYED
    rate_limit_delay = 1.6

    def __init__(self, config=None):
        super().__init__(config)
        self.last_paste_count = 0

    def is_configured(self) -> bool:
        return bool(os.getenv("HIBP_API_KEY"))

    def _query(self, email: str) -> list[BreachResult]:
        breaches: list[BreachResult] = []
        api_key = os.getenv("HIBP_API_KEY")
        if api_key:
            breaches = self._fetch_breaches(email, api_key)
            self._check_hibp_pastes(email, api_key)
            return breaches

        # No key: try direct call (likely 401)
        return self._fetch_breaches(email, None)

    @staticmethod
    def _headers(api_key: str | None) -> dict[str, str]:
        headers = {"user-agent": SOURCE_USER_AGENT, "Accept": "application/json"}
        if api_key:
            headers["hibp-api-key"] = api_key
        return headers

    def _get(self, path: str, email: str, api_key: str | None, timeout: int) -> requests.Response:
        """GET ``{_HIBP_API}/{path}/{email}`` and honour the HIBP rate limit."""
        url = f"{_HIBP_API}/{path}/{urllib.parse.quote(email, safe='')}"
        if path == "breachedaccount":
            url += "?truncateResponse=false"
        try:
            return request_provider("GET", url, headers=self._headers(api_key), timeout=timeout)
        finally:
            time.sleep(self.rate_limit_delay)

    def _fetch_breaches(self, email: str, api_key: str | None) -> list[BreachResult]:
        # Without an API key HIBP answers 401: that is "not checked", not "clean"
        label = "HIBP API" if api_key else "HIBP direct call"
        try:
            response = self._get("breachedaccount", email, api_key, timeout=15)
            if self._response_ok(response):
                return [self._from_hibp_dict(b) for b in response.json()]
            if response.status_code != 404:
                # SECURITY: never log the response body — it can contain breach
                # names tied to the queried email (PII). Log the status only.
                logger.warning(f"{label} returned status {response.status_code}")
        except Exception as exc:
            self._record_failure(exc)
            # The keyless call is expected to fail; only a keyed failure is an error.
            log = logger.error if api_key else logger.debug
            log("%s failed: %s", label, type(exc).__name__)
        return []

    def _check_hibp_pastes(self, email: str, api_key: str) -> None:
        self.last_paste_count = 0
        try:
            response = self._get("pasteaccount", email, api_key, timeout=10)

            if response.status_code == 200:
                pastes = response.json()
                self.last_paste_count = len(pastes)
            elif response.status_code == 404:
                self.last_paste_count = 0
            else:
                self._record_failure(f"pastes: HTTP {response.status_code}")
                logger.warning(f"HIBP paste check returned {response.status_code}")
        except Exception as exc:
            self._record_failure(exc)
            logger.error(f"HIBP paste check failed: {type(exc).__name__}")

    def _from_hibp_dict(self, breach: dict) -> BreachResult:
        return BreachResult(
            name=breach.get("Name", "Unknown"),
            title=breach.get("Title", breach.get("Name", "Unknown")),
            breach_date=breach.get("BreachDate", "Unknown"),
            description=breach.get("Description", ""),
            data_classes=breach.get("DataClasses", ["Email addresses"]),
            is_verified=bool(breach.get("IsVerified", False)),
            is_sensitive=bool(breach.get("IsSensitive", False)),
            source="HaveIBeenPwned"
        )

    def _health_check(self) -> SourceHealth:
        start = time.time()
        try:
            response = request_provider("HEAD", f"{_HIBP_API}/breaches", timeout=5)
            elapsed = int((time.time() - start) * 1000)
            available = response.status_code < 500
            last_error = None if available else f"HTTP {response.status_code}"
            return SourceHealth(available=available, last_error=last_error, response_time_ms=elapsed)
        except Exception as exc:
            elapsed = int((time.time() - start) * 1000)
            return SourceHealth(available=False, last_error=str(exc), response_time_ms=elapsed)
