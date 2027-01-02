"""HTTPS client for the MediaWiki search and article extract endpoints."""
import re
import time
from dataclasses import dataclass
from urllib.parse import quote

from _version import __version__
from utils.http_response import request_provider
from utils.sanitize import redact_urls_in_text

_LANGUAGE = re.compile(r"[a-z0-9]+(?:-[a-z0-9]+)*", re.ASCII)
_USER_AGENT = f"CrawlLama/{__version__} (https://github.com/arn-c0de/Crawllama)"

# Overload errors, sent with HTTP 200. They pass quickly, so they are worth a second try.
_BUSY_ERRORS = frozenset({"ratelimited", "maxlag", "readonly", "cirrussearch-too-busy-error"})
_BUSY_DELAY = 1.0


@dataclass(frozen=True)
class WikiPage:
    title: str
    url: str
    content: str
    disambiguation: bool
    alternatives: tuple[str, ...]


def _origin(lang: str) -> str:
    if not isinstance(lang, str) or len(lang) > 32 or _LANGUAGE.fullmatch(lang.lower()) is None:
        raise ValueError("Invalid Wikipedia language code")
    return f"https://{lang.lower()}.wikipedia.org"


def _query(origin: str, timeout: float, **params) -> dict:
    result = _request(origin, timeout, params)
    if _error_code(result) in _BUSY_ERRORS:
        time.sleep(_BUSY_DELAY)
        result = _request(origin, timeout, params)
    if code := _error_code(result):
        raise ValueError(f"Wikipedia API error: {code}")
    if "generator" in params and isinstance(result, dict) and "query" not in result:
        return {}  # a search without hits
    if not isinstance(result, dict) or not isinstance(query := result.get("query"), dict):
        raise ValueError("Invalid Wikipedia response")
    return query


def _error_code(result: object) -> str | None:
    """Code of an API error, limited to the characters MediaWiki uses in codes."""
    error = result.get("error") if isinstance(result, dict) else None
    if not isinstance(error, dict):
        return None
    return re.sub(r"[^\w-]", "", str(error.get("code")), flags=re.ASCII)[:60] or "unknown"


def _request(origin: str, timeout: float, params: dict) -> object:
    response = request_provider(
        "GET", f"{origin}/w/api.php", timeout=timeout, headers={"User-Agent": _USER_AGENT},
        params={"action": "query", "format": "json", "formatversion": 2, **params},
    )
    response.raise_for_status()
    if response.status_code != 200:
        raise ValueError("Unexpected Wikipedia HTTP status")
    return response.json()


def wiki_search(subject: str, *, lang: str = "en", results: int = 3, timeout: float = 5) -> list[str]:
    result = _query(
        _origin(lang), timeout, list="search", srlimit=results, srprop="",
        srsearch=redact_urls_in_text(subject, for_sharing=True),
    )
    return [
        row["title"] for row in result.get("search", [])
        if isinstance(row, dict) and isinstance(row.get("title"), str) and "|" not in row["title"]
    ][:results]


def wiki_page(
    title: str, *, lang: str = "en", sentences: int = 0, characters: int = 0, timeout: float = 5
) -> WikiPage | None:
    if not title or "|" in title:
        return None
    origin = _origin(lang)
    params = {
        "titles": title, "redirects": 1, "prop": "extracts|pageprops",
        "ppprop": "disambiguation", "exintro": 1, "explaintext": 1,
    }
    if characters:
        params["exchars"] = characters
    else:
        params.update(prop="extracts|pageprops|links", pllimit=5, plnamespace=0)
        if sentences > 0:
            params["exsentences"] = min(sentences, 10)
    return _first_page(_query(origin, timeout, **params), origin)


def wiki_best_match(subject: str, *, lang: str = "en", characters: int = 300, timeout: float = 5) -> WikiPage | None:
    """Introduction of the first search hit, with one request instead of a search and a page lookup."""
    origin = _origin(lang)
    return _first_page(_query(
        origin, timeout, generator="search", gsrlimit=1,
        gsrsearch=redact_urls_in_text(subject, for_sharing=True),
        prop="extracts|pageprops", ppprop="disambiguation", exintro=1, explaintext=1, exchars=characters,
    ), origin)


def _first_page(query: dict, origin: str) -> WikiPage | None:
    page = next(iter(query.get("pages", [])), None)
    if not isinstance(page, dict) or "missing" in page or not isinstance(canonical := page.get("title"), str):
        return None
    content = page.get("extract")
    return WikiPage(
        title=canonical,
        url=f"{origin}/wiki/{quote(canonical.replace(' ', '_'), safe='')}",
        content=content if isinstance(content, str) else "",
        disambiguation="disambiguation" in page.get("pageprops", {}),
        alternatives=tuple(
            row["title"] for row in page.get("links", [])
            if isinstance(row, dict) and isinstance(row.get("title"), str)
        )[:5],
    )
