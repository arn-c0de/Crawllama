"""Web search tool using DuckDuckGo with fallback support."""
import html
import logging
import math
import os
import re
import time
from collections.abc import Callable, Iterable, Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from itertools import chain
from queue import Empty, SimpleQueue
from threading import Thread
from typing import Any, NamedTuple
from urllib.parse import urlsplit

import requests
from ddgs.ddgs import DDGS as _DDGS
from ddgs.exceptions import DDGSException, TimeoutException
from ddgs.results import ResultsAggregator
from ddgs.similarity import SimpleFilterRanker

from core import live_sources
from tools.search_options import DEFAULT_PROVIDERS, DEFAULT_TIMEOUT
from tools.search_ranking import (
    DEFAULT_RANKING_PROFILE,
    DEFAULT_REGION,
    NO_SEARCH_RESULTS,
    rerank_results,
    resolve_query_settings,
    resolve_ranking_profile,  # noqa: F401 - re-exported (tests import it from here)
)
from utils import tor_mode
from utils.content_sanitizer import filter_prompt_injection
from utils.domain_blacklist import filter_safe_urls
from utils.http_response import PROVIDER_BODY_LIMIT, NoRedirectSession, read_response_body, request_provider
from utils.parallel_search import parallel_map
from utils.patterns import unique_by_url
from utils.proxy_validator import ProxyValidator, remote_dns_proxy
from utils.sanitize import redact_urls_in_text, sanitize_url_for_reference
from utils.text_cleaner import truncate_at_word
from utils.validators import ALLOWED_SCHEMES, host_matches_domain, url_host

logger = logging.getLogger("crawllama")

# DDGS logs raw backend exceptions, which can include query URLs or proxy
# credentials. CrawlLama logs the sanitized error at its search boundary.
logging.getLogger("ddgs").propagate = False


class _HttpxRequestLogFilter(logging.Filter):
    """Keep the request method, origin and response status in HTTPX logs."""

    def filter(self, record: logging.LogRecord) -> bool:
        if (
            isinstance(record.msg, str) and record.msg.startswith("HTTP Request: ")
            and isinstance(record.args, tuple) and len(record.args) > 1
        ):
            method, url, *status = record.args
            try:
                target = urlsplit(str(url))
                origin = f"{target.scheme}://{target.netloc.rsplit('@', 1)[-1]}"
            except ValueError:
                origin = "[redacted]"
            record.args = (method, origin, *status)
        return True


logging.getLogger("httpx").addFilter(_HttpxRequestLogFilter())


# With this many hits the remaining engines only get a short grace period. A
# single Wikipedia hit, usually the first to arrive, is not enough.
_ENOUGH_HITS = 8
# Working engines answer within about two seconds, also over Tor.
_ENGINE_GRACE_SECONDS = 1.5


class DDGS(_DDGS):
    """Keep CrawlLama queries out of DDGS's process-wide network cache and don't wait for stalled engines."""

    def text(self, query: str, **kwargs: Any) -> list[dict[str, Any]]:
        """Ask all engines at once and return once there are enough hits.

        Upstream waits for every engine it started. A single one that never
        answers then costs the whole timeout on every search.
        """
        max_results = kwargs.pop("max_results", 10)
        engines = self._get_engines("text", kwargs.pop("backend", "auto"))
        replies: SimpleQueue[tuple[list | None, Exception | None]] = SimpleQueue()

        def ask(engine: Any) -> None:
            try:
                replies.put((engine.search(query, **kwargs), None))
            except Exception as exc:  # noqa: BLE001 - one failed engine must not end the search
                replies.put((None, exc))

        # Daemon threads: an abandoned request must not delay the process exit.
        for engine in engines:
            Thread(target=ask, args=(engine,), name="ddgs-engine", daemon=True).start()

        found: ResultsAggregator = ResultsAggregator({"href", "image", "url", "embed_url"})
        error: Exception | None = None
        deadline = time.monotonic() + (self._timeout or DEFAULT_TIMEOUT)
        for _ in engines:
            try:
                hits, failure = replies.get(timeout=max(0.0, deadline - time.monotonic()))
            except Empty:
                error = error or TimeoutException("timed out")
                break
            error = failure or error
            if hits:
                had_enough = len(found) >= _ENOUGH_HITS
                found.extend(hits)
                if not had_enough and len(found) >= _ENOUGH_HITS:
                    deadline = min(deadline, time.monotonic() + _ENGINE_GRACE_SECONDS)
            if max_results and len(found) >= max_results:
                break

        if not len(found):
            raise error or DDGSException("No results found.")
        ranked = SimpleFilterRanker().rank(found.extract_dicts(), query)
        return ranked[:max_results] if max_results else ranked

    def _get_network_client(self) -> None:
        # Another DDGS instance may have enabled DHT. Its client is shared
        # upstream and does not inherit this search's proxy settings.
        return None


class SearchSetupError(ValueError):
    """A provider is not set up correctly. The message names no address or query."""


def _describe_error(exc: BaseException) -> str:
    """Exception text that is safe to log.

    The message of a requests/DDGS error contains the request URL and with it
    the user's search query (``...?q=<query>``), which must not reach the log.
    """
    if isinstance(exc, SearchSetupError):
        return str(exc)
    status = getattr(getattr(exc, "response", None), "status_code", None)
    return f"{type(exc).__name__} (HTTP {status})" if status else type(exc).__name__

# Length caps for result fields that flow into the LLM prompt
_MAX_TITLE_CHARS = 180
_MAX_SNIPPET_CHARS = 320

# Per-domain result cap for supplemental "site:" searches
_MAX_SUPPLEMENTAL_RESULTS = 5

# Likely domains taken from one query for supplemental lookups
_MAX_DOMAIN_CANDIDATES = 2

# Neither pattern may start or end inside a longer word, an e-mail address
# ("bob.smith@acme.com") or an excluded term ("-example.com").
_WORD_START = r"(?<![\w@.+%-])(?<![^/:]/)"
_WORD_END = r"(?!\.?[\w@+-])"
# Multi-label domains (www.example.com, shop.co.uk) are captured whole
_DOMAIN_RE = re.compile(_WORD_START + r"(?:[a-z0-9](?:[a-z0-9\-]{0,61}[a-z0-9])?\.)+[a-z]{2,}" + _WORD_END)
# Parts of one character or digits only are dates, versions and plain words
# ("2026-12-31", "covid-19", "e-mail"), not brands.
_BRAND_RE = re.compile(
    _WORD_START + r"(?!(?:[a-z0-9]+-)*(?:[a-z0-9]|[0-9]+)(?![a-z0-9]))[a-z0-9]+(?:-[a-z0-9]+)+" + _WORD_END
)
# File and library names look like domains: "node.js", "main.py"
_FILE_SUFFIXES = frozenset({
    "bat", "cfg", "conf", "cpp", "css", "csv", "doc", "docx", "exe", "gif", "htm", "html", "ini", "java",
    "jpeg", "jpg", "js", "json", "jsx", "log", "md", "pdf", "php", "png", "pptx", "py", "sql", "svg",
    "toml", "ts", "tsx", "txt", "xls", "xlsx", "xml", "yaml", "yml",
})


def _sanitize_text_fragment(text: str, max_chars: int = _MAX_SNIPPET_CHARS) -> str:
    """Remove HTML artifacts and normalize short text fragments (titles/snippets).

    SECURITY: search snippets/titles are attacker-influenceable (SEO, poisoned
    indexes) and flow straight into the LLM prompt, so they receive the same
    prompt-injection filtering as full page reads.
    """
    if not text:
        return ""

    cleaned = redact_urls_in_text(html.unescape(str(text)), for_sharing=True)
    cleaned = re.sub(r"<[^>]+>", " ", cleaned)  # strip HTML tags
    cleaned = cleaned.replace("\x00", " ")
    cleaned = re.sub(r"\s+", " ", cleaned).strip()

    # Remove obvious raw markup leftovers
    cleaned = re.sub(r"(?:&lt;|&gt;|<|>){2,}", " ", cleaned).strip()

    # Strip prompt-injection payloads (decodes obfuscation, filters patterns).
    cleaned = redact_urls_in_text(filter_prompt_injection(cleaned), for_sharing=True)

    return truncate_at_word(cleaned, max_chars, rstrip=True)


def _result_address(value: object) -> str | None:
    """Accept a usable HTTP link without resolving any host during result parsing."""
    if not isinstance(value, str):
        return None
    address = value.strip()
    if not address or not address.isprintable() or " " in address:
        return None
    try:
        parts = urlsplit(address)
        if parts.scheme not in ALLOWED_SCHEMES or not parts.hostname or parts.username is not None:
            return None
        if parts.port == 0 or "\\" in parts.netloc:
            return None
    except ValueError:
        return None
    return address


def _normalize_hits(
    items: Iterable[object], *, url_keys: tuple[str, ...], snippet_keys: tuple[str, ...],
) -> list[dict[str, str]]:
    """Ignore individual malformed hits and normalize provider-specific fields."""
    results = []
    for item in items:
        if not isinstance(item, dict):
            continue
        address = next((url for key in url_keys if (url := _result_address(item.get(key)))), None)
        if address is None:
            continue
        title = item.get("title")
        snippet = next((text for key in snippet_keys if isinstance(text := item.get(key), str) and text), "")
        results.append({
            "title": _sanitize_text_fragment(title if isinstance(title, str) else "", _MAX_TITLE_CHARS),
            "url": address,
            "snippet": _sanitize_text_fragment(snippet),
        })
    return results


def _rank_hits(
    results: list[dict[str, str]], query: str, profile: str, limit: int,
) -> list[dict[str, str]]:
    """Apply one blacklist snapshot and count only unique usable hits toward the limit."""
    unique = list(unique_by_url(results))
    allowed = set(filter_safe_urls([row["url"] for row in unique]))
    kept = [row for row in unique if row["url"] in allowed]
    return rerank_results(query, kept, ranking_profile=profile)[:limit]


def _extract_domain_candidates(query: str, region: str) -> list[str]:
    """Extract likely domain candidates from a query for supplemental site-specific lookups."""
    lowered_query = (query or "").lower()
    if not lowered_query or "site:" in lowered_query:
        return []

    explicit_domains = [
        domain for domain in _DOMAIN_RE.findall(lowered_query)
        if domain.rpartition(".")[2] not in _FILE_SUFFIXES
    ]
    if explicit_domains:
        return list(dict.fromkeys(explicit_domains))[:_MAX_DOMAIN_CANDIDATES]

    tld = ".de" if (region or "").lower().startswith("de-") else ".com"
    brands = dict.fromkeys(_BRAND_RE.findall(lowered_query))
    return [f"{brand}{tld}" for brand in brands][:_MAX_DOMAIN_CANDIDATES]


def _confirmed_domains(domains: list[str], query: str, results: list[dict[str, str]]) -> list[str]:
    """Drop guessed domains unless a result comes from a site of that name.

    A hyphenated word may be a brand ("mercedes-benz") or an ordinary compound
    ("Python-Version"). Searching an invented site costs up to half a minute.
    """
    labels = {label for result in results for label in url_host(result.get("url", "")).split(".")}
    lowered_query = query.lower()
    return [domain for domain in domains if domain in lowered_query or domain.partition(".")[0] in labels]


def _host_matches_domain(url: str, domain: str) -> bool:
    """Check if URL host matches domain (exact or subdomain)."""
    return host_matches_domain(url_host(url), domain)


def _merge_unique_results(
    primary: list[dict[str, str]],
    secondary: list[dict[str, str]],
) -> list[dict[str, str]]:
    """Merge search results without duplicate URLs."""
    return list(unique_by_url(chain(primary, secondary), strip=True))


def _promote_domain_matches(results: list[dict[str, str]], domains: list[str]) -> list[dict[str, str]]:
    """Move the first result of each domain to the front so it appears in source references."""
    promoted: dict[str, dict[str, str]] = {}
    for domain in domains:
        match = next(
            (result for result in results
             if result["url"] not in promoted and _host_matches_domain(result["url"], domain)),
            None,
        )
        if match is not None:
            promoted[match["url"]] = match
    return [*promoted.values(), *(result for result in results if result["url"] not in promoted)]


def _ddgs_with_retry(work, label: str, max_retries: int = 2):
    """Run a DDGS operation with exponential-backoff retries.

    ``work`` is a zero-arg callable that performs the search and returns a list
    of result dicts. Returns that list, or ``None`` if every attempt failed.
    Empty searches are repeated too: ddgs raises "No results found." when the
    engines it asked refused the request (HTTP 202/403/429), and picks others next time.
    """
    delay = 1.0
    for attempt in range(max_retries + 1):
        try:
            return work()
        except (ConnectionError, TimeoutError, OSError) as e:
            logger.warning(f"DDGS {label} connection error on attempt {attempt + 1}/{max_retries + 1}: {_describe_error(e)}")
        except Exception as e:
            logger.error(f"DDGS {label} failed with unexpected error: {_describe_error(e)}")
        if attempt < max_retries:
            logger.info(f"Retrying {label} in {delay}s...")
            time.sleep(delay)
            delay *= 2  # Exponential backoff
        else:
            logger.error(f"All DDGS {label} retry attempts failed")
    return None


#: ddgs >= 9 only knows on/moderate/off; config.json documents off/moderate/strict
_DDGS_SAFESEARCH = {"strict": "on", "on": "on", "moderate": "moderate", "off": "off"}


def _ddgs_safesearch(value: str | None) -> str:
    """Map a configured safesearch level onto the values ddgs accepts."""
    return _DDGS_SAFESEARCH.get(str(value or "moderate").strip().lower(), "moderate")


def ddgs_search_proxy() -> str | None:
    """Choose one proxy for the entire DDGS metasearch request."""
    proxies = ProxyValidator.load_from_env().get_proxies()
    proxy = tor_mode.ddgs_proxy() or os.getenv("DDGS_PROXY") or proxies.get("https") or proxies.get("http")
    return remote_dns_proxy(proxy) if proxy else None


def _collect_text_results(
    query: str,
    max_results: int,
    region: str,
    safesearch: str,
    timeout: float,
) -> list[dict[str, str]]:
    """Run a DDGS text search and normalize the raw results."""
    with DDGS(proxy=ddgs_search_proxy(), timeout=math.ceil(timeout)) as ddgs:
        search_results = ddgs.text(
            query,
            max_results=max_results,
            region=region,
            safesearch=_ddgs_safesearch(safesearch),
        )

        return _normalize_hits(
            search_results, url_keys=("href", "link", "url"), snippet_keys=("body", "snippet", "description"),
        )


class _ResolvedQuery(NamedTuple):
    text: str
    region: str
    profile: str


def _resolve(
    query: str | _ResolvedQuery, profile: str, region: str = DEFAULT_REGION,
) -> _ResolvedQuery:
    """Keep local operators out of the request and resolve them only once across providers."""
    if isinstance(query, _ResolvedQuery):
        return query
    return _ResolvedQuery(*resolve_query_settings(
        redact_urls_in_text(query or "", for_sharing=True), profile, default_region=region
    ))


def web_search(
    query: str | _ResolvedQuery,
    max_results: int = 3,
    region: str = DEFAULT_REGION,
    safesearch: str = "moderate",
    ranking_profile: str = DEFAULT_RANKING_PROFILE,
    *,
    timeout: float = DEFAULT_TIMEOUT,
    max_retries: int = 2,
) -> list[dict[str, str]]:
    """
    Search the web using DuckDuckGo.

    Args:
        query: Search query
        max_results: Maximum number of results
        region: Region code (default: de-de, should be passed from config)
        safesearch: Safe search level (off, moderate, strict)
        max_retries: Further attempts after a failed or empty search

    Returns:
        List of search result dictionaries with title, url, snippet
    """
    cleaned_query, effective_region, effective_profile = _resolve(query, ranking_profile, region)
    if not cleaned_query or max_results <= 0:
        return []

    logger.info("Starting web search")
    logger.info(
        "Search preferences resolved | profile=%s | region=%s",
        effective_profile,
        effective_region,
    )

    try:
        results = _ddgs_with_retry(
            lambda: _collect_text_results(cleaned_query, max_results, effective_region, safesearch, timeout),
            "search",
            max_retries=max_retries,
        )
        if results is None:
            return []

        ranked = _rank_hits(results, cleaned_query, effective_profile, max_results)
        logger.info("Found %d usable results from %d DuckDuckGo hits", len(ranked), len(results))
        return ranked

    except Exception as e:
        logger.error(f"Web search failed with critical error: {_describe_error(e)}")
        return []


_found: ContextVar[list[dict] | None] = ContextVar("crawllama_found_results", default=None)


@contextmanager
def collect_results() -> Iterator[list[dict]]:
    """Collect the hits behind the text that the web search tool returns."""
    hits: list[dict] = []
    token = _found.set(hits)
    try:
        yield hits
    finally:
        _found.reset(token)


def note_results(results: list[dict[str, str]]) -> list[dict[str, str]]:
    """Report *results* to :func:`collect_results` and return them unchanged."""
    live_sources.report(results)
    hits = _found.get()
    if hits is not None:
        hits.extend(results or ())
    return results


def format_search_results(results: list[dict[str, str]]) -> str:
    """
    Format search results for LLM consumption.

    Args:
        results: List of search result dictionaries

    Returns:
        Formatted string
    """
    if not results:
        return NO_SEARCH_RESULTS

    formatted = []
    for i, result in enumerate(results, 1):
        formatted.append(f"{i}. **{redact_urls_in_text(result['title'], for_sharing=True)}**")
        formatted.append(f"   URL: {sanitize_url_for_reference(result['url'])}")
        formatted.append(f"   {redact_urls_in_text(result['snippet'], for_sharing=True)}\n")

    return "\n".join(formatted)


def _require_api_key(provider: str, api_key: str | None, env_var: str) -> str:
    """Return the explicit or environment API key; raise if neither is set."""
    api_key = api_key or os.getenv(env_var)
    if not api_key:
        logger.warning(f"{provider} API key not configured")
        raise ValueError(f"{provider} API key not configured")
    return api_key


def _run_api_search(
    provider: str,
    env_var: str,
    query: str | _ResolvedQuery,
    max_results: int,
    api_key: str | None,
    ranking_profile: str,
    send: Callable[[str, str], requests.Response],
    extract_items: Callable[[dict], list[dict]],
    url_key: str,
    snippet_key: str,
) -> list[dict[str, str]]:
    """Shared pipeline of the API-key search providers.

    ``send(api_key, query)`` performs the HTTP request and ``extract_items``
    picks the hit list out of the decoded JSON body. Request and HTTP errors
    are logged and re-raised so ``search_with_fallback`` can try the next
    provider.
    """
    query, _, effective_profile = _resolve(query, ranking_profile)
    if not query or max_results <= 0:
        return []
    api_key = _require_api_key(provider, api_key, env_var)

    try:
        response = send(api_key, query)
        response.raise_for_status()
        if response.status_code != 200:
            raise requests.HTTPError(f"{provider} returned HTTP {response.status_code}")

        items = extract_items(response.json())
        results = _normalize_hits(items, url_keys=(url_key,), snippet_keys=(snippet_key,))
        return _rank_hits(results, query, effective_profile, max_results)

    except Exception as e:
        logger.error(f"{provider} search failed: {_describe_error(e)}")
        raise


# Brave rejects a larger "count" per request
_BRAVE_MAX_COUNT = 20

# Brave rejects other country codes
_BRAVE_COUNTRIES = frozenset({
    "AR", "AU", "AT", "BE", "BR", "CA", "CL", "CN", "DE", "DK", "ES", "FI", "FR", "GB", "HK", "ID", "IN",
    "IT", "JP", "KR", "MX", "MY", "NL", "NO", "NZ", "PH", "PL", "PT", "RU", "SA", "SE", "TR", "TW", "US", "ZA",
})
_SAFESEARCH_LEVELS = {"strict": "strict", "on": "strict", "moderate": "moderate", "off": "off"}

# DuckDuckGo region parts that are no ISO codes
_ISO_COUNTRIES = {"uk": "gb"}
_ISO_LANGUAGES = {"jp": "ja", "kr": "ko", "zh": "zh-cn", "tzh": "zh-tw"}


def _region_codes(region: str | None) -> tuple[str, str] | None:
    """ISO ``(country, language)`` of a DuckDuckGo region; None for no or the worldwide region."""
    country, _, language = (region or "").strip().lower().partition("-")
    if not country or not language or country in ("wt", "xa"):
        return None
    return _ISO_COUNTRIES.get(country, country), _ISO_LANGUAGES.get(language, language)


def _brave_preferences(region: str | None, safesearch: str | None) -> dict[str, str]:
    params = {}
    codes = _region_codes(region)
    if codes and codes[0].upper() in _BRAVE_COUNTRIES:
        params["country"] = codes[0].upper()
    if safesearch is not None:
        params["safesearch"] = _SAFESEARCH_LEVELS.get(str(safesearch).strip().lower(), "moderate")
    return params


def _serper_preferences(region: str | None) -> dict[str, str]:
    codes = _region_codes(region)
    return {"gl": codes[0], "hl": codes[1]} if codes else {}


def brave_search(
    query: str | _ResolvedQuery,
    max_results: int = 3,
    api_key: str | None = None,
    ranking_profile: str = DEFAULT_RANKING_PROFILE,
    *,
    timeout: float = DEFAULT_TIMEOUT,
    region: str | None = None,
    safesearch: str | None = None,
) -> list[dict[str, str]]:
    """
    Search using Brave Search API as fallback.

    Args:
        query: Search query
        max_results: Maximum number of results
        api_key: Brave API key (or from env)
        region: DuckDuckGo region code such as de-de
        safesearch: Safe search level (off, moderate, strict)

    Returns:
        List of search results
    """
    return _run_api_search(
        "Brave", "BRAVE_API_KEY", query, max_results, api_key, ranking_profile,
        send=lambda key, cleaned_query: request_provider(
            "GET",
            "https://api.search.brave.com/res/v1/web/search",
            headers={"Accept": "application/json", "X-Subscription-Token": key},
            params={
                "q": cleaned_query, "count": min(max_results, _BRAVE_MAX_COUNT),
                **_brave_preferences(region, safesearch),
            },
            timeout=timeout,
        ),
        extract_items=lambda body: body.get("web", {}).get("results", []),
        url_key="url",
        snippet_key="description",
    )


def serper_search(
    query: str | _ResolvedQuery,
    max_results: int = 3,
    api_key: str | None = None,
    ranking_profile: str = DEFAULT_RANKING_PROFILE,
    *,
    timeout: float = DEFAULT_TIMEOUT,
    region: str | None = None,
) -> list[dict[str, str]]:
    """
    Search using Serper API as fallback.

    Args:
        query: Search query
        max_results: Maximum number of results
        api_key: Serper API key (or from env)
        region: DuckDuckGo region code such as de-de

    Returns:
        List of search results
    """
    return _run_api_search(
        "Serper", "SERPER_API_KEY", query, max_results, api_key, ranking_profile,
        send=lambda key, cleaned_query: request_provider(
            "POST",
            "https://google.serper.dev/search",
            headers={"X-API-KEY": key, "Content-Type": "application/json"},
            json={"q": cleaned_query, "num": max_results, **_serper_preferences(region)},
            timeout=timeout,
        ),
        extract_items=lambda body: body.get("organic", []),
        url_key="link",
        snippet_key="snippet",
    )


def _searxng_endpoint(address: str) -> str:
    """Search address of the configured instance. Queries leave the local network only encrypted."""
    parts = urlsplit(address.strip())
    host = parts.hostname or ""
    local = tor_mode.is_local_bypass_host(host)
    if not host or parts.username is not None or parts.query or parts.fragment or (
        parts.scheme != "https" and not (parts.scheme == "http" and local)
    ):
        raise SearchSetupError("SEARXNG_URL must be an HTTPS address, or HTTP in the local network")
    # A local instance is reached directly and then asks the search engines over its own connection.
    if local and tor_mode.is_tor_enabled() and os.getenv("SEARXNG_USES_TOR", "").strip().lower() not in ("1", "true"):
        raise SearchSetupError("Tor mode skips the local SearXNG instance unless SEARXNG_USES_TOR=true confirms it uses Tor")
    return f"{address.strip().rstrip('/')}/search"


def _searxng_request(endpoint: str, params: dict[str, str | int], timeout: float) -> requests.Response:
    """Ask the instance, without a proxy if it runs in the local network."""
    if not tor_mode.is_local_bypass_host(urlsplit(endpoint).hostname or ""):
        return request_provider("GET", endpoint, params=params, timeout=timeout)
    with _DirectSession() as session, session.get(
        endpoint, params=params, timeout=timeout, allow_redirects=False, stream=True
    ) as response:
        response._content = read_response_body(
            response, PROVIDER_BODY_LIMIT, requests.RequestException("SearXNG response exceeds size limit")
        )
        return response


class _DirectSession(NoRedirectSession):
    def merge_environment_settings(self, url, proxies, stream, verify, cert):
        settings = super().merge_environment_settings(url, proxies, stream, verify, cert)
        settings["proxies"] = {}
        return settings


def _searxng_preferences(region: str | None, safesearch: str | None) -> dict[str, str | int]:
    level = _SAFESEARCH_LEVELS.get(str(safesearch or "moderate").strip().lower(), "moderate")
    params: dict[str, str | int] = {"safesearch": ("off", "moderate", "strict").index(level)}
    if codes := _region_codes(region):
        params["language"] = f"{codes[1].partition('-')[0]}-{codes[0].upper()}"
    return params


def searxng_search(
    query: str | _ResolvedQuery,
    max_results: int = 3,
    ranking_profile: str = DEFAULT_RANKING_PROFILE,
    *,
    timeout: float = DEFAULT_TIMEOUT,
    region: str | None = None,
    safesearch: str | None = None,
) -> list[dict[str, str]]:
    """Search with the SearXNG instance at ``SEARXNG_URL``. It must allow the JSON format."""
    def send(address: str, cleaned_query: str) -> requests.Response:
        response = _searxng_request(
            _searxng_endpoint(address),
            {"q": cleaned_query, "format": "json", **_searxng_preferences(region, safesearch)},
            timeout,
        )
        if response.status_code == 403:
            logger.error("SearXNG refused the request. Add 'json' to search.formats in its settings.yml.")
        return response

    return _run_api_search(
        "SearXNG", "SEARXNG_URL", query, max_results, None, ranking_profile,
        send=send, extract_items=lambda body: body.get("results", []), url_key="url", snippet_key="content",
    )


def _supplement_missing_domains(
    results: list[dict[str, str]],
    domain_candidates: list[str],
    query: _ResolvedQuery,
    max_results: int,
    safesearch: str,
    timeout: float,
) -> list[dict[str, str]]:
    """Run site:-scoped searches for expected domains missing from results.

    If supplemental results are found, they are merged in and the combined
    list is reranked; otherwise the original results are returned unchanged.
    """
    missing_domains = [
        domain for domain in domain_candidates
        if not any(_host_matches_domain(result.get("url", ""), domain) for result in results)
    ]
    if not missing_domains:
        return results

    def search_domain(domain: str) -> list[dict[str, str]]:
        logger.info("Domain-focused supplemental search: %s", domain)
        return web_search(
            query._replace(text=f"site:{domain} {query.text}"),
            max_results=max(1, min(_MAX_SUPPLEMENTAL_RESULTS, max_results)),
            safesearch=safesearch,
            timeout=timeout,
            # The first search already has results: don't wait long for extras
            max_retries=1,
        )

    supplemental_results = list(chain.from_iterable(parallel_map(search_domain, missing_domains)))
    if not supplemental_results:
        return results

    merged_results = _merge_unique_results(results, supplemental_results)
    return rerank_results(query.text, merged_results, ranking_profile=query.profile)


def _duckduckgo_search(
    query: _ResolvedQuery, limit: int, safesearch: str, timeout: float,
) -> list[dict[str, str]]:
    results = web_search(query, max_results=limit, safesearch=safesearch, timeout=timeout)
    if not results:
        return []
    domains = _confirmed_domains(_extract_domain_candidates(query.text, query.region), query.text, results)
    if not domains:
        return results[:limit]
    try:
        results = _supplement_missing_domains(results, domains, query, limit, safesearch, timeout)
    except Exception as exc:
        # A failed optional lookup must not discard a successful first response.
        logger.warning("Supplemental search failed: %s", _describe_error(exc))
    return _promote_domain_matches(results, domains)[:limit]


def search_with_fallback(
    query: str,
    max_results: int = 3,
    region: str = DEFAULT_REGION,
    safesearch: str = "moderate",
    ranking_profile: str = DEFAULT_RANKING_PROFILE,
    *,
    providers: tuple[str, ...] = DEFAULT_PROVIDERS,
    timeout: float = DEFAULT_TIMEOUT,
) -> list[dict[str, str]]:
    """Try configured providers in order until one returns usable results."""
    resolved = _resolve(query, ranking_profile, region)
    if not resolved.text or max_results <= 0:
        return []

    for name in providers:
        try:
            if name == "duckduckgo":
                results = _duckduckgo_search(resolved, max_results, safesearch, timeout)
            elif name == "brave":
                results = brave_search(
                    resolved, max_results, timeout=timeout, region=resolved.region, safesearch=safesearch,
                )
            elif name == "searxng":
                results = searxng_search(
                    resolved, max_results, timeout=timeout, region=resolved.region, safesearch=safesearch,
                )
            else:
                results = serper_search(resolved, max_results, timeout=timeout, region=resolved.region)
        except Exception as exc:
            logger.warning("%s search failed: %s", name, _describe_error(exc))
            continue
        if results:
            return results
    return []
