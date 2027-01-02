"""History of a company, read from archived versions of its website.

One version per year is loaded, each with at most one linked imprint or about
page, and compared with the one before. What a page shows is reported as an
observed change; conclusions drawn from it are kept apart as inferred changes.
No language model is involved.
"""
from __future__ import annotations

import logging
import re
import time
from collections.abc import Callable
from dataclasses import asdict, dataclass, replace
from datetime import date
from typing import Any
from urllib.parse import urljoin

from core.osint.archive_provider import (
    FIRST_ARCHIVE_YEAR,
    RETRY_PAUSE_SECONDS,
    ArchiveCoverage,
    ArchiveError,
    ArchiveProvider,
    Snapshot,
    WaybackProvider,
    normalize_domain,
)
from core.osint.company_intel import CompanyIntelligence
from utils.safe_fetch import SafeFetcher
from utils.text_cleaner import get_text_cleaner, parse_html
from utils.validators import host_matches_domain, url_host

logger = logging.getLogger("crawllama")

_MAX_SNAPSHOTS = 12
_MAX_RUN_SECONDS = 120.0
_MAX_ITEMS = 40
_MAX_TEXT = 120
_MAX_PAGE_TEXT = 60_000
_LISTED_ITEMS = 5
_CACHE_VERSION = 2

_LINKED_PAGE_RE = re.compile(r"impressum|imprint|legal[\s_-]?notice|about|über[\s_-]?uns|ueber[\s_-]?uns|management", re.IGNORECASE)
_MENU_NAME_RE = re.compile(r"(?:^|[-_])(?:main|top|site|primary)?(?:nav|menu|navigation|navbar)(?:$|[-_])", re.IGNORECASE)
# Pages with legal details first, they name the managers as well
_LEGAL_PAGE_RE = re.compile(r"impressum|imprint|legal", re.IGNORECASE)
_ROLES = {
    "ceo": "CEO", "chief executive officer": "CEO", "cfo": "CFO", "chief financial officer": "CFO",
    "cto": "CTO", "chief technology officer": "CTO", "president": "President",
    "vorstandsvorsitzender": "CEO", "vorstandsvorsitzende": "CEO",
    "geschäftsführer": "Managing director", "geschäftsführerin": "Managing director",
    "managing director": "Managing director",
}
_ROLE = "|".join(sorted(map(re.escape, _ROLES), key=len, reverse=True))
_NAME = r"((?:Dr\. |Prof\. )?[A-ZÄÖÜ][a-zäöüß]+(?:-[A-ZÄÖÜ][a-zäöüß]+)? (?:[A-Z]\. )?[A-ZÄÖÜ][a-zäöüß]+(?:-[A-ZÄÖÜ][a-zäöüß]+)?)"
_ROLE_NAME_RE = re.compile(rf"\b(?i:({_ROLE}))\b(?: of [\w .&-]{{2,40}}?)?\s*[:,–-]?\s+{_NAME}")
_NAME_ROLE_RE = re.compile(rf"{_NAME}\s*(?:,|–|-|\()\s*(?i:({_ROLE}))\b")
_REGISTER_RE = re.compile(r"\b(HR[AB])\s*(?:Nr\.?|No\.?|:)?\s*(\d{2,7})\b")
_VAT_RE = re.compile(r"\b(DE|AT\s?U)\s?(\d{3}\s?\d{3}\s?\d{2,3})\b")
_ACQUISITION_RE = re.compile(
    r"\b(?:(?:was|been|is now|wurde) (?:acquired|taken over|übernommen)(?: by| von)?|acquired by|übernommen von"
    r"|(?:is |now )?part of the [A-Z][\w&-]+ group|ein Unternehmen der [A-ZÄÖÜ][\w&-]+)\b[^.!?\n]{0,60}"
)
_WORD_RE = re.compile(r"[^\W\d_]{3,}")
_TITLE_FILLERS = frozenset({
    "the", "and", "for", "und", "der", "die", "das", "home", "homepage", "page", "startseite", "start",
    "welcome", "willkommen", "website", "official", "site", "bei", "com", "www", "inc", "gmbh", "ltd",
})


@dataclass(frozen=True)
class TimelineEvent:
    """A change between two archived versions."""

    date: str  # of the version that first shows the change
    after: str  # of the version before, which did not show it
    category: str  # website, rebrand, domain-change, leadership, product, contact, legal, acquisition
    description: str
    sources: tuple[str, ...]
    confidence: float
    kind: str  # verified (seen on the pages) or inferred (concluded from them)


@dataclass(frozen=True)
class _Version:
    """Extracted data of one version, with the address to cite."""

    date: str
    source: str
    page: dict[str, Any]

    def _parts(self) -> list[dict]:
        return [part for part in (self.page, self.page.get("linked")) if part]

    @property
    def has_linked(self) -> bool:
        return bool(self.page.get("linked"))

    def items(self, field: str) -> set[str]:
        return {item for part in self._parts() for item in part[field]}


def _plain(text: str, limit: int = _MAX_TEXT) -> str:
    """Page text as one short line that cannot add Markdown or links to the report."""
    text = re.sub(r"[\x00-\x1f\x7f\u200b-\u200f\u2028-\u202e\u2066-\u2069`*_\[\]<>|\\]+", " ", text)
    text = " ".join(text.split())
    return text if len(text) <= limit else text[:limit - 1].rstrip() + "…"


def _limited(items) -> list[str]:
    return sorted({item for item in items if item})[:_MAX_ITEMS]


def _leaders(text: str) -> list[str]:
    """"Role: Name" of every manager named next to a role."""
    found = [(match[1], match[2]) for match in _ROLE_NAME_RE.finditer(text)]
    found += [(match[2], match[1]) for match in _NAME_ROLE_RE.finditer(text)]
    return _limited(f"{_ROLES[role.lower()]}: {_plain(name, 60)}" for role, name in found)


def _menus(soup) -> list:
    """Menus of a page. Before HTML5 only an id or a class told them apart."""
    return soup.find_all(["nav", "menu"])[:5] or [
        *soup.find_all(id=_MENU_NAME_RE)[:3], *soup.find_all(class_=_MENU_NAME_RE)[:3],
    ]


def extract_page(html: str, domain: str) -> dict[str, Any]:
    """The comparable facts of one page. Only these are kept, never the HTML."""
    soup = parse_html(html)
    canonical = soup.find("link", rel="canonical")
    canonical_host = url_host(str(canonical.get("href") or "")).removeprefix("www.") if canonical else ""
    menu = [
        _plain(link.get_text(" "), 40)
        for area in _menus(soup) for link in area.find_all("a")[:_MAX_ITEMS]
    ]
    contact = get_text_cleaner().extract_contact_info(soup)
    title = _plain(soup.title.get_text(" ")) if soup.title else ""
    # Not clean_html(): it drops short lines, and an imprint consists of those
    for tag in soup(["script", "style", "nav", "template"]):
        tag.decompose()
    text = " ".join(soup.get_text(" ").split())[:_MAX_PAGE_TEXT]
    acquisition = _ACQUISITION_RE.search(text)
    return {
        "title": title,
        "canonical_host": canonical_host if canonical_host and not host_matches_domain(canonical_host, domain) else "",
        "menu": _limited(item for item in menu if len(item) > 2),
        "emails": _limited(_plain(mail.lower()) for mail in contact.get("emails", [])),
        "phones": _limited(re.sub(r"(?!^\+)\D", "", phone) for phone in contact.get("phones", [])),
        "leaders": _leaders(text),
        "legal": _limited(
            [f"{match[1]} {match[2]}" for match in _REGISTER_RE.finditer(text)]
            + ["VAT " + re.sub(r"\s", "", match[0]) for match in _VAT_RE.finditer(text)]
        ),
        "acquisition": _plain(acquisition[0]) if acquisition else "",
    }


def _linked_page(html: str, base_url: str, domain: str) -> str:
    """Address of the imprint or about page that the home page links to, or ""."""
    candidates = []
    for link in parse_html(html).find_all("a", href=True)[:500]:
        url = urljoin(base_url, str(link["href"])).split("#")[0]
        label = f"{link.get_text(' ')} {link['href']}"
        if (
            _LINKED_PAGE_RE.search(label) and url.startswith(("http://", "https://")) and len(url) < 500
            and host_matches_domain(url_host(url), domain) and url.rstrip("/") != base_url.rstrip("/")
        ):
            candidates.append((not _LEGAL_PAGE_RE.search(label), len(candidates), url))
    return min(candidates)[2] if candidates else ""


def _select(snapshots: list[Snapshot], limit: int) -> list[Snapshot]:
    """At most *limit* versions, evenly spread, always with the first and the last."""
    if len(snapshots) <= limit:
        return snapshots
    step = (len(snapshots) - 1) / (limit - 1)
    return [snapshots[round(index * step)] for index in range(limit)]


def _list(items) -> str:
    names = sorted(items)
    more = len(names) - _LISTED_ITEMS
    return ", ".join(names[:_LISTED_ITEMS]) + (f" and {more} more" if more > 0 else "")


def _title_words(title: str) -> set[str]:
    return {word for word in _WORD_RE.findall(title.lower()) if word not in _TITLE_FILLERS}


# Field of a page, category and wording of its changes
_SET_FIELDS = (
    ("menu", "product", "Menu entries"),
    ("leaders", "leadership", "Named managers"),
    ("emails", "contact", "Email addresses"),
    ("phones", "contact", "Phone numbers"),
    ("legal", "legal", "Register and VAT numbers"),
)


def _compare(before: _Version, after: _Version) -> list[tuple[TimelineEvent, Callable[[_Version], bool]]]:
    """Changes between two versions, each with a test whether a later version still shows it."""
    found: list[tuple[TimelineEvent, Callable[[_Version], bool]]] = []

    def add(category: str, description: str, holds: Callable[[_Version], bool], *, inferred: bool = False) -> None:
        found.append((TimelineEvent(
            after.date, before.date, category, description, (before.source, after.source),
            0.5 if inferred else 0.75, "inferred" if inferred else "verified",
        ), holds))

    old, new = before.page, after.page
    if old["title"] and new["title"] and old["title"] != new["title"]:
        add("website", f'Page title changed from "{old["title"]}" to "{new["title"]}"',
            lambda later, title=new["title"]: later.page["title"] == title)
        old_words, new_words = _title_words(old["title"]), _title_words(new["title"])
        if old_words and new_words and not old_words & new_words:
            add("rebrand", f'Possible rebranding: the titles "{old["title"]}" and "{new["title"]}" share no word',
                lambda later: not old_words & _title_words(later.page["title"]), inferred=True)

    host = new["canonical_host"]
    if host and host != old["canonical_host"]:
        add("domain-change", f"The page names {host} as its main address",
            lambda later: later.page["canonical_host"] == host)
        add("domain-change", f"Possible move of the website to {host}",
            lambda later: later.page["canonical_host"] == host, inferred=True)

    if new["acquisition"] and not old["acquisition"]:
        add("acquisition", f'Possible change of ownership, the page says: "{new["acquisition"]}"',
            lambda later: bool(later.page["acquisition"]), inferred=True)

    for field, category, label in _SET_FIELDS:
        earlier, later_items = before.items(field), after.items(field)
        # Without the imprint of one version, its entries are unknown, not gone
        removed = earlier - later_items if after.has_linked or not before.has_linked else set()
        added = later_items - earlier if before.has_linked or not after.has_linked else set()
        if field == "menu" and not (earlier and later_items):
            continue  # A page without a recognizable menu says nothing about the offers
        if removed:
            add(category, f"{label} no longer shown: {_list(removed)}",
                lambda later, gone=removed, name=field: not gone & later.items(name))
        if added:
            add(category, f"{label} new: {_list(added)}",
                lambda later, kept=added, name=field: bool(kept & later.items(name)))
        if field == "leaders":
            for role in sorted({item.split(": ")[0] for item in removed} & {item.split(": ")[0] for item in added}):
                old_names = _list(item.split(": ")[1] for item in removed if item.startswith(role + ": "))
                new_names = _list(item.split(": ")[1] for item in added if item.startswith(role + ": "))
                add("leadership", f"Possible change of {role}: {old_names} followed by {new_names}",
                    lambda later, kept=added: bool(kept & later.items("leaders")), inferred=True)
    return found


def build_timeline(versions: list[_Version]) -> list[TimelineEvent]:
    """All changes, oldest first. One that the next version confirms is more certain."""
    events = []
    for index in range(1, len(versions)):
        following = versions[index + 1] if index + 1 < len(versions) else None
        for event, holds in _compare(versions[index - 1], versions[index]):
            confirmed = following is not None and holds(following)
            events.append(replace(event, confidence=round(event.confidence + 0.2, 2)) if confirmed else event)
    return events


class CompanyHistoryIntelligence:
    """Timeline and archive coverage of a company's website."""

    def __init__(self, config: dict | None = None, *, cache=None, provider: ArchiveProvider | None = None,
                 live_fetcher: SafeFetcher | None = None):
        self.config = config or {}
        self.cache = cache
        self.provider = provider or WaybackProvider()
        self._live_fetcher = live_fetcher or SafeFetcher()

    # ----- entry points -----

    def list_coverage(self, company_name: str, domain: str | None = None) -> dict[str, Any]:
        """First and last archived day and the number of archived days per year."""
        resolved = self.resolve_domain(company_name, domain)
        if not resolved:
            return self._no_domain(company_name, domain)
        try:
            coverage = self._cached(
                f"coverage:{resolved}", lambda: self.provider.coverage(resolved).to_dict()
            )
        except ArchiveError as error:
            return {"error": str(error), "company_name": company_name, "domain": resolved}
        # JSON keys of the cache are text
        years = {int(year): count for year, count in coverage["years"].items()}
        return {**coverage, "years": years, "company_name": company_name}

    def analyze(
        self, company_name: str, domain: str | None = None, from_year: int | None = None, to_year: int | None = None,
    ) -> dict[str, Any]:
        """Compare one version per year and return the timeline."""
        error = self._check_years(from_year, to_year)
        if error:
            return {"error": error, "company_name": company_name}
        resolved = self.resolve_domain(company_name, domain)
        if not resolved:
            return self._no_domain(company_name, domain)
        deadline = time.monotonic() + _MAX_RUN_SECONDS
        try:
            rows = self._cached(
                f"list:{resolved}:{from_year}:{to_year}:{date.today().year}",
                lambda: [asdict(item) for item in self.provider.list_snapshots(resolved, from_year, to_year)],
            )
        except ArchiveError as archive_error:
            return {"error": str(archive_error), "company_name": company_name, "domain": resolved}
        listed = [Snapshot(**row) for row in rows]
        selected = _select(listed, _MAX_SNAPSHOTS)
        versions, skipped = self._load(selected, resolved, deadline)
        if to_year is None or to_year >= date.today().year:
            live = self._live_version(resolved) if time.monotonic() < deadline else None
            if live is not None:
                versions.append(live)
        return {
            "company_name": company_name,
            "domain": resolved,
            "from_year": from_year,
            "to_year": to_year,
            "versions": [{"date": version.date, "url": version.source} for version in versions],
            "available_years": len(listed),
            "skipped": skipped,
            "timeline": [asdict(event) for event in build_timeline(versions)],
        }

    def resolve_domain(self, company_name: str, domain: str | None = None) -> str:
        """The given domain, a domain used as name, or the one a web search suggests."""
        if domain:
            return normalize_domain(domain)
        direct = normalize_domain(company_name)
        if direct:
            return direct
        company = CompanyIntelligence(self.config)
        name = company._escape_search_term(company_name)
        if not name:
            return ""
        results = company._search(f'"{name}" official website', company._build_search_params(""))
        return normalize_domain(company._pick_likely_company_domain(name, company._extract_domains(results)))

    # ----- loading -----

    def _cached(self, key: str, load: Callable[[], Any]) -> Any:
        key = f"company-history:{_CACHE_VERSION}:{key}"
        known = self.cache.get(key) if self.cache is not None else None
        if known is not None:
            return known
        value = load()
        if self.cache is not None and value is not None:
            self.cache.set(key, value)
        return value

    def _load(self, snapshots: list[Snapshot], domain: str, deadline: float) -> tuple[list[_Version], int]:
        """Extract the versions until the time is up; the number left out is reported."""
        loaded: dict[Snapshot, dict[str, Any]] = {}
        for attempt in range(2):
            missing = [snapshot for snapshot in snapshots if snapshot not in loaded]
            if attempt and missing:
                # The archive refuses connections for a short time after many requests
                if time.monotonic() + RETRY_PAUSE_SECONDS >= deadline:
                    break
                time.sleep(RETRY_PAUSE_SECONDS + 1)
            for snapshot in missing:
                if time.monotonic() >= deadline:
                    logger.info("Company history stopped at its time limit")
                    break
                page = self._cached(
                    f"page:{snapshot.raw_url}", lambda item=snapshot: self._extract_snapshot(item, domain)
                )
                if page is not None:
                    loaded[snapshot] = page
        versions = [
            _Version(snapshot.date, snapshot.archive_url, loaded[snapshot]) for snapshot in snapshots if snapshot in loaded
        ]
        return versions, len(snapshots) - len(versions)

    def _extract_snapshot(self, snapshot: Snapshot, domain: str) -> dict[str, Any] | None:
        html = self.provider.fetch_snapshot(snapshot)
        if not html:
            return None

        def load(url: str) -> str | None:
            return self.provider.fetch_snapshot(Snapshot(snapshot.timestamp, url))

        return self._extract(html, snapshot.original_url, domain, load)

    def _live_version(self, domain: str) -> _Version | None:
        """The website as it is today. Not cached and optional."""
        def load(url: str) -> str | None:
            try:
                response = self._live_fetcher.get(url, timeout=15, max_size_mb=2)
            except (ValueError, OSError):
                return None
            return response.text if response is not None else None

        url = f"https://{domain}/"
        html = load(url)
        return _Version(date.today().isoformat(), url, self._extract(html, url, domain, load)) if html else None

    @staticmethod
    def _extract(html: str, url: str, domain: str, load: Callable[[str], str | None]) -> dict[str, Any]:
        page = extract_page(html, domain)
        linked_url = _linked_page(html, url, domain)
        linked = load(linked_url) if linked_url else None
        page["linked"] = {**extract_page(linked, domain), "menu": []} if linked else None
        return page

    # ----- messages and reports -----

    @staticmethod
    def _check_years(from_year: int | None, to_year: int | None) -> str:
        this_year = date.today().year
        if any(year is not None and not FIRST_ARCHIVE_YEAR <= year <= this_year for year in (from_year, to_year)):
            return f"Years must be between {FIRST_ARCHIVE_YEAR} and {this_year}."
        if from_year and to_year and from_year > to_year:
            return "The first year is after the last one."
        return ""

    @staticmethod
    def _no_domain(company_name: str, domain: str | None) -> dict[str, Any]:
        problem = "This is not a valid domain." if domain else "No website was found for this company."
        return {"error": f"{problem} Name it with domain:example.com.", "company_name": company_name}

    @staticmethod
    def format_coverage(data: dict[str, Any]) -> str:
        if data.get("error"):
            return f"⚠️ Archive coverage failed: {data['error']}"
        lines = ["## Archive Coverage", "", f"- **Company:** {_plain(data['company_name'])}", f"- **Domain:** {data['domain']}"]
        if not data["total_snapshots"]:
            return "\n".join([*lines, "", "The archive has no versions of this website."])
        lines += [
            f"- **First version:** {data['first_snapshot']}",
            f"- **Latest version:** {data['last_snapshot']}",
            f"- **Archived days:** {data['total_snapshots']}",
            "", "| Year | Archived days |", "| --- | --- |",
        ]
        lines += [f"| {year} | {count} |" for year, count in data["years"].items()]
        return "\n".join(lines)

    @staticmethod
    def format_report(data: dict[str, Any]) -> str:
        if data.get("error"):
            return f"⚠️ Company history failed: {data['error']}"
        versions = data["versions"]
        lines = ["## Company History", "", f"- **Company:** {_plain(data['company_name'])}", f"- **Domain:** {data['domain']}"]
        if versions:
            lines.append(f"- **Compared versions:** {len(versions)}, from {versions[0]['date']} to {versions[-1]['date']}")
        if data["skipped"]:
            lines.append(f"- **Versions that could not be loaded:** {data['skipped']}. Changes between them may be missing.")
        if len(versions) < 2:
            return "\n".join([*lines, "", "Fewer than two versions could be loaded, so there is nothing to compare."])
        for kind, heading, empty in (
            ("verified", "Observed Changes", "No changes found in the compared versions."),
            ("inferred", "Inferred Changes (not confirmed)", "None."),
        ):
            lines.append(f"\n### {heading}")
            events = [event for event in data["timeline"] if event["kind"] == kind]
            for event in events:
                before, after = event["sources"]
                lines.append(
                    f"- **{event['after']} to {event['date']}** ({event['category']}, confidence "
                    f"{event['confidence']:.0%}): {event['description']} ([before]({_link(before)}), [after]({_link(after)}))"
                )
            if not events:
                lines.append(f"- {empty}")
        return "\n".join(lines)


def _link(url: str) -> str:
    """An address that cannot end a Markdown link early."""
    return re.sub(r"[()\s<>]", lambda match: f"%{ord(match[0]):02X}", url)


__all__ = ["ArchiveCoverage", "CompanyHistoryIntelligence", "TimelineEvent", "build_timeline", "extract_page"]
