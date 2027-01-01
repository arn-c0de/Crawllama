"""Base classes and data models for breach sources."""
from __future__ import annotations

import functools
import logging
import time
from abc import ABC, abstractmethod
from collections.abc import Callable
from dataclasses import dataclass, field
from enum import Enum

import requests

from _version import __version__
from utils.http_response import request_provider

logger = logging.getLogger("crawllama")

# One User-Agent for every breach-source request, so it cannot drift per source.
SOURCE_USER_AGENT = f"CrawlLama-OSINT/{__version__}"


class SourceType(str, Enum):
    API_KEYED = "api_keyed"
    API_FREE = "api_free"
    LOCAL_DB = "local_db"
    WEB_SCRAPE = "web_scrape"


@dataclass
class SourceHealth:
    available: bool
    last_error: str | None = None
    response_time_ms: int | None = None


@dataclass
class BreachResult:
    name: str
    title: str
    breach_date: str
    description: str
    data_classes: list[str]
    is_verified: bool
    is_sensitive: bool
    source: str
    metadata: dict[str, object] = field(default_factory=dict)

    @classmethod
    def email_hit(
        cls,
        name: str,
        *,
        source: str,
        description: str,
        title: str | None = None,
        breach_date: str = "Unknown",
        is_verified: bool = False,
        data_classes: list[str] | None = None,
        metadata: dict[str, object] | None = None,
    ) -> BreachResult:
        """A sensitive hit for an email address; *title* defaults to *name*."""
        return cls(
            name=name,
            title=name if title is None else title,
            breach_date=breach_date,
            description=description,
            data_classes=["Email addresses"] if data_classes is None else data_classes,
            is_verified=is_verified,
            is_sensitive=True,
            source=source,
            metadata={} if metadata is None else metadata,
        )

    def to_dict(self) -> dict[str, object]:
        data: dict[str, object] = {
            "Name": self.name,
            "Title": self.title,
            "BreachDate": self.breach_date,
            "Description": self.description,
            "DataClasses": self.data_classes,
            "IsVerified": self.is_verified,
            "IsSensitive": self.is_sensitive,
            "Source": self.source
        }
        if self.metadata:
            data["Metadata"] = self.metadata
        return data


def guarded_query(label: str) -> Callable:
    """Make a source query method record any exception and return ``[]``.

    The failure is logged at DEBUG as ``"<label> failed: ..."``; without this
    guard ``BreachSource.query`` would log the same failure at ERROR.
    """
    def decorator(func: Callable) -> Callable:
        @functools.wraps(func)
        def wrapper(self, *args, **kwargs):
            try:
                return func(self, *args, **kwargs)
            except Exception as exc:
                self._record_failure(exc)
                logger.debug(f"{label} failed: {type(exc).__name__}")
                return []
        return wrapper
    return decorator


class BreachSource(ABC):
    """Abstract base class for breach sources."""

    name: str = "base"
    source_type: SourceType = SourceType.API_FREE
    rate_limit_delay: float = 1.0

    def __init__(self, config: dict | None = None):
        self.config = config or {}

    def is_configured(self) -> bool:
        return True

    last_error: str | None = None

    def query(self, email: str) -> list[BreachResult]:
        """Query source for breaches. Never raises; returns empty list on error.

        A failed lookup (HTTP error, exception) is recorded in ``last_error``
        so callers can tell "no breaches" apart from "source unavailable".
        """
        self.last_error = None
        try:
            results = self._query(email)
            return results or []
        except Exception as exc:
            logger.error(f"Breach source '{self.name}' query failed: {type(exc).__name__}")
            self._record_failure(exc)
            return []

    def _record_failure(self, reason: object) -> None:
        """Remember why the current query failed (see ``last_error``)."""
        self.last_error = type(reason).__name__ if isinstance(reason, BaseException) else str(reason)

    def _response_ok(self, response, no_data_codes: tuple[int, ...] = (404,)) -> bool:
        """True for HTTP 200; ``no_data_codes`` mean "nothing found"; anything
        else (401/429/5xx...) is recorded as a source failure."""
        if response.status_code == 200:
            return True
        if response.status_code not in no_data_codes:
            self._record_failure(f"HTTP {response.status_code}")
        return False

    def _request(self, method: str, url: str, **kwargs) -> requests.Response | None:
        """Send the request, wait out the rate limit, return the response if usable.

        ``None`` means "no data" or a recorded failure (see ``_response_ok``).
        """
        try:
            response = request_provider(method, url, **kwargs)
        finally:
            time.sleep(self.rate_limit_delay)
        return response if self._response_ok(response) else None

    def health_check(self) -> SourceHealth:
        """Check source health. Never raises; returns unavailable on error."""
        try:
            return self._health_check()
        except Exception as exc:
            logger.debug(f"Health check failed for '{self.name}': {exc}")
            return SourceHealth(available=False, last_error=str(exc))

    @abstractmethod
    def _query(self, email: str) -> list[BreachResult]:
        raise NotImplementedError

    def _health_check(self) -> SourceHealth:
        return SourceHealth(available=True)
