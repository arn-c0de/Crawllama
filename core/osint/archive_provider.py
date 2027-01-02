"""Archived versions of a website, loaded from the Wayback Machine."""
from __future__ import annotations

import ipaddress
import json
import logging
import re
from collections import Counter
from dataclasses import asdict, dataclass
from typing import Protocol
from urllib.parse import urlencode

from utils.safe_fetch import SafeFetcher
from utils.tor_mode import is_tor_enabled

logger = logging.getLogger("crawllama")

FIRST_ARCHIVE_YEAR = 1996
_CDX_URL = "https://web.archive.org/cdx/search/cdx"
_FIELDS = ("timestamp", "original", "mimetype", "statuscode", "digest")
_TIMESTAMP_RE = re.compile(r"\d{14}")
_DOMAIN_RE = re.compile(r"(?=.{4,253}$)(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+(?:xn--[a-z0-9-]{1,59}|[a-z]{2,63})")
# One row per day is enough to count by year, and 30 years have fewer days
_MAX_COVERAGE_ROWS = 15_000
_MAX_YEAR_ROWS = 100
_TIMEOUT_SECONDS = 30
# The archive drops connections of clients that ask too fast, for a short time
_REQUESTS_PER_SECOND = 0.5
RETRY_PAUSE_SECONDS = 15
_NO_ACCESS = "The Wayback Machine did not answer or does not allow this request. Try again later."
_TOR_HINT = " Tor mode is on, and the archive may not answer requests from Tor."


class ArchiveError(Exception):
    """The archive could not be asked; the message can be shown to the user."""


def normalize_domain(value: str) -> str:
    """Lower-case ASCII host of *value* without "www.", or "" if it is no public domain name."""
    host = re.sub(r"^[a-z]+://", "", value.strip().lower()).split("/")[0].rstrip(".")
    try:
        host = host.encode("idna").decode("ascii").removeprefix("www.")
    except UnicodeError:
        return ""
    try:
        ipaddress.ip_address(host)
        return ""
    except ValueError:
        return host if _DOMAIN_RE.fullmatch(host) else ""


@dataclass(frozen=True)
class Snapshot:
    """One archived version of a page."""

    timestamp: str  # YYYYMMDDhhmmss
    original_url: str
    mimetype: str = "text/html"
    statuscode: str = "200"
    digest: str = ""

    @property
    def date(self) -> str:
        return f"{self.timestamp[:4]}-{self.timestamp[4:6]}-{self.timestamp[6:8]}"

    @property
    def archive_url(self) -> str:
        """Address of the version for people, with the archive's toolbar."""
        return f"https://web.archive.org/web/{self.timestamp}/{self.original_url}"

    @property
    def raw_url(self) -> str:
        """Address of the unchanged original page."""
        return f"https://web.archive.org/web/{self.timestamp}id_/{self.original_url}"


@dataclass(frozen=True)
class ArchiveCoverage:
    """When a website was archived. Counts are days with at least one version."""

    domain: str
    first_snapshot: str
    last_snapshot: str
    total_snapshots: int
    years: dict[int, int]
    provider: str

    def to_dict(self) -> dict:
        return asdict(self)


class ArchiveProvider(Protocol):
    """What the comparison needs from an archive."""

    name: str

    def list_snapshots(self, domain: str, from_year: int | None, to_year: int | None) -> list[Snapshot]: ...

    def fetch_snapshot(self, snapshot: Snapshot) -> str | None: ...

    def coverage(self, domain: str) -> ArchiveCoverage: ...


class WaybackProvider:
    """Wayback Machine of the Internet Archive. Requests go only to web.archive.org."""

    name = "web.archive.org"

    def __init__(self, fetcher: SafeFetcher | None = None, *, max_page_mb: int = 2):
        self._fetcher = fetcher or SafeFetcher(
            allowed_domains={self.name}, requests_per_second=_REQUESTS_PER_SECOND,
            circuit_breaker_timeout=RETRY_PAUSE_SECONDS,
        )
        self._max_page_mb = max_page_mb

    def list_snapshots(self, domain: str, from_year: int | None = None, to_year: int | None = None) -> list[Snapshot]:
        """The first successful version of the home page in every year, oldest first."""
        rows = self._query(domain, _FIELDS, "timestamp:4", _MAX_YEAR_ROWS, from_year, to_year)
        return sorted((Snapshot(*row) for row in rows), key=lambda snapshot: snapshot.timestamp)

    def coverage(self, domain: str) -> ArchiveCoverage:
        """Count archived days by year without loading any page."""
        stamps = sorted(row[0] for row in self._query(domain, ("timestamp",), "timestamp:8", _MAX_COVERAGE_ROWS))
        return ArchiveCoverage(
            domain=domain,
            first_snapshot=Snapshot(stamps[0], domain).date if stamps else "",
            last_snapshot=Snapshot(stamps[-1], domain).date if stamps else "",
            total_snapshots=len(stamps),
            years=dict(sorted(Counter(int(stamp[:4]) for stamp in stamps).items())),
            provider=self.name,
        )

    def fetch_snapshot(self, snapshot: Snapshot) -> str | None:
        """HTML of a version, or None if it cannot be loaded."""
        try:
            response = self._fetcher.get(snapshot.raw_url, timeout=_TIMEOUT_SECONDS, max_size_mb=self._max_page_mb)
        except (ValueError, OSError) as error:
            logger.info("Archived page skipped (%s)", type(error).__name__)
            return None
        if response is None or "html" not in response.headers.get("Content-Type", "text/html").lower():
            return None
        if "charset" not in response.headers.get("Content-Type", "").lower():
            response.encoding = response.apparent_encoding
        return response.text

    def _query(
        self, domain: str, fields: tuple[str, ...], collapse: str, limit: int,
        from_year: int | None = None, to_year: int | None = None,
    ) -> list[list[str]]:
        """Valid rows of the archive's index for the home page of *domain*."""
        parameters: list[tuple[str, str | int]] = [
            ("url", domain), ("output", "json"), ("fl", ",".join(fields)), ("filter", "statuscode:200"),
            ("filter", "mimetype:text/html"), ("collapse", collapse), ("limit", limit),
        ]
        parameters += [(name, year) for name, year in (("from", from_year), ("to", to_year)) if year]
        try:
            response = self._fetcher.get(f"{_CDX_URL}?{urlencode(parameters)}", timeout=_TIMEOUT_SECONDS, max_size_mb=5)
        except (ValueError, OSError) as error:
            # Also raised if robots.txt could not be loaded, so this need not be a refusal
            raise ArchiveError(_NO_ACCESS + (_TOR_HINT if is_tor_enabled() else "")) from error
        if response is None:
            raise ArchiveError("The Wayback Machine cannot be reached. Try again later." + (_TOR_HINT if is_tor_enabled() else ""))
        try:
            # An unknown page is an empty reply, not an empty list
            rows = json.loads(response.text) if response.text.strip() else []
        except ValueError as error:
            raise ArchiveError("The Wayback Machine sent an unreadable reply. Try again later.") from error
        if not isinstance(rows, list):
            raise ArchiveError("The Wayback Machine sent an unexpected reply. Try again later.")
        return [  # The first row names the fields, and its timestamp is no number
            row for row in rows
            if isinstance(row, list) and len(row) == len(fields) and all(isinstance(cell, str) for cell in row)
            and _TIMESTAMP_RE.fullmatch(row[0])
        ]
