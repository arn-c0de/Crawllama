"""Web search tool using DuckDuckGo with fallback support."""
import html
import logging
import math
import os
import re
import time
from collections.abc import Callable, Iterable
from itertools import chain
from typing import NamedTuple
from urllib.parse import urlsplit

import requests
from ddgs import DDGS
from ddgs.exceptions import DDGSException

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
from utils.parallel_search import parallel_map
from utils.patterns import unique_by_url
from utils.text_cleaner import truncate_at_word
from utils.validators import ALLOWED_SCHEMES, host_matches_domain, url_host

logger = logging.getLogger("crawllama")


def _describe_error(exc: BaseException) -> str:
    """Exception text that is safe to log.

    The message of a requests/DDGS error contains the request URL and with it
    the user's search query (``...?q=<query>``), which must not reach the log.
    """
    status = getattr(getattr(exc, "response", None), "status_code", None)
    return f"{type(exc).__name__} (HTTP {status})" if status else type(exc).__name__

# Length caps for result fields that flow into the LLM prompt
_MAX_TITLE_CHARS = 180
_MAX_SNIPPET_CHARS = 320

# Per-domain result cap for supplemental "site:" searches
_MAX_SUPPLEMENTAL_RESULTS = 5

# Likely domains taken from one query for supplemental lookups
_MAX_DOMAIN_CANDIDATES = 2


def _sanitize_text_fragment(text: str, max_chars: int = _MAX_SNIPPET_CHARS) -> str:
    """Remove HTML artifacts and normalize short text fragments (titles/snippets).

    SECURITY: search snippets/titles are attacker-influenceable (SEO, poisoned
    indexes) and flow straight into the LLM prompt, so they receive the same
    prompt-injection filtering as full page reads.
    """
    if not text:
        return ""

    cleaned = html.unescape(str(text))
    cleaned = re.sub(r"<[^>]+>", " ", cleaned)  # strip HTML tags
    cleaned = cleaned.replace("\x00", " ")
    cleaned = re.sub(r"\s+", " ", cleaned).strip()

    # Remove obvious raw markup leftovers
    cleaned = re.sub(r"(?:&lt;|&gt;|<|>){2,}", " ", cleaned).strip()

    # Strip prompt-injection payloads (decodes obfuscation, filters patterns).
    cleaned = filter_prompt_injection(cleaned)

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

    # Multi-label domains (www.example.com, shop.co.uk) must be captured whole
    explicit_domains = re.findall(
        r"\b(?:[a-z0-9](?:[a-z0-9\-]{0,61}[a-z0-9])?\.)+[a-z]{2,}\b", lowered_query
    )
    if explicit_domains:
        return list(dict.fromkeys(explicit_domains))[:_MAX_DOMAIN_CANDIDATES]

    tld = ".de" if (region or "").lower().startswith("de-") else ".com"
    brand_tokens = re.findall(r"\b[a-z0-9]+(?:-[a-z0-9]+)+\b", lowered_query)
    candidates: list[str] = []
    for token in brand_tokens:
        if len(token) < 4:
            continue
        domain = f"{token}{tld}"
        if domain not in candidates:
            candidates.append(domain)
    return candidates[:_MAX_DOMAIN_CANDIDATES]


def _host_matches_domain(url: str, domain: str) -> bool:
    """Check if URL host matches domain (exact or subdomain)."""
    return host_matches_domain(url_host(url), domain)


def _merge_unique_results(
    primary: list[dict[str, str]],
    secondary: list[dict[str, str]],
) -> list[dict[str, str]]:
    """Merge search results without duplicate URLs."""
    return list(unique_by_url(chain(primary, secondary), strip=True))


def _promote_domain_matches(
    results: list[dict[str, str]],
    domains: list[str],
    max_promoted_per_domain: int = 1,
) -> list[dict[str, str]]:
    """Move domain-matching results to the front so they appear in source references."""
    if not results or not domains:
        return results

    promoted: list[dict[str, str]] = []
    remaining: list[dict[str, str]] = []
    promoted_urls = set()

    for domain in domains:
        promoted_count = 0
        for result in results:
            url = (result.get("url") or "").strip()
            if not url or url in promoted_urls:
                continue
            if _host_matches_domain(url, domain):
                promoted.append(result)
                promoted_urls.add(url)
                promoted_count += 1
                if promoted_count >= max_promoted_per_domain:
                    break

    for result in results:
        url = (result.get("url") or "").strip()
        if not url or url in promoted_urls:
            continue
        remaining.append(result)

    return promoted + remaining


def _is_empty_search(exc: Exception) -> bool:
    """ddgs reports a successful search without hits as an exception."""
    return type(exc) is DDGSException and str(exc) == "No results found."


def _ddgs_with_retry(work, label: str, max_retries: int = 2, retry_delay: float = 1.0):
    """Run a DDGS operation with exponential-backoff retries.

    ``work`` is a zero-arg callable that performs the search and returns a list
    of result dicts. Returns that list, or ``None`` if every attempt failed.
    """
    delay = retry_delay
    for attempt in range(max_retries + 1):
        try:
            return work()
        except (ConnectionError, TimeoutError, OSError) as e:
            logger.warning(f"DDGS {label} connection error on attempt {attempt + 1}/{max_retries + 1}: {_describe_error(e)}")
        except Exception as e:
            if _is_empty_search(e):
                logger.info("DDGS %s returned no results", label)
                return []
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


def _collect_text_results(
    query: str,
    max_results: int,
    region: str,
    safesearch: str,
    timeout: float,
) -> list[dict[str, str]]:
    """Run a DDGS text search and normalize the raw results."""
    with DDGS(proxy=tor_mode.ddgs_proxy(), timeout=math.ceil(timeout)) as ddgs:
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
    return _ResolvedQuery(*resolve_query_settings(query, profile, default_region=region))


def web_search(
    query: str | _ResolvedQuery,
    max_results: int = 3,
    region: str = DEFAULT_REGION,
    safesearch: str = "moderate",
    ranking_profile: str = DEFAULT_RANKING_PROFILE,
    *,
    timeout: float = DEFAULT_TIMEOUT,
) -> list[dict[str, str]]:
    """
    Search the web using DuckDuckGo.

    Args:
        query: Search query
        max_results: Maximum number of results
        region: Region code (default: de-de, should be passed from config)
        safesearch: Safe search level (off, moderate, strict)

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
        )
        if results is None:
            return []

        ranked = _rank_hits(results, cleaned_query, effective_profile, max_results)
        logger.info("Found %d usable results from %d DuckDuckGo hits", len(ranked), len(results))
        return ranked

    except Exception as e:
        logger.error(f"Web search failed with critical error: {_describe_error(e)}")
        return []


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
        formatted.append(f"{i}. **{result['title']}**")
        formatted.append(f"   URL: {result['url']}")
        formatted.append(f"   {result['snippet']}\n")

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

        items = extract_items(response.json())
        results = _normalize_hits(items, url_keys=(url_key,), snippet_keys=(snippet_key,))
        return _rank_hits(results, query, effective_profile, max_results)

    except Exception as e:
        logger.error(f"{provider} search failed: {_describe_error(e)}")
        raise


def brave_search(
    query: str | _ResolvedQuery,
    max_results: int = 3,
    api_key: str | None = None,
    ranking_profile: str = DEFAULT_RANKING_PROFILE,
    *,
    timeout: float = DEFAULT_TIMEOUT,
) -> list[dict[str, str]]:
    """
    Search using Brave Search API as fallback.

    Args:
        query: Search query
        max_results: Maximum number of results
        api_key: Brave API key (or from env)

    Returns:
        List of search results
    """
    return _run_api_search(
        "Brave", "BRAVE_API_KEY", query, max_results, api_key, ranking_profile,
        send=lambda key, cleaned_query: requests.get(
            "https://api.search.brave.com/res/v1/web/search",
            headers={"Accept": "application/json", "X-Subscription-Token": key},
            params={"q": cleaned_query, "count": max_results},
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
) -> list[dict[str, str]]:
    """
    Search using Serper API as fallback.

    Args:
        query: Search query
        max_results: Maximum number of results
        api_key: Serper API key (or from env)

    Returns:
        List of search results
    """
    return _run_api_search(
        "Serper", "SERPER_API_KEY", query, max_results, api_key, ranking_profile,
        send=lambda key, cleaned_query: requests.post(
            "https://google.serper.dev/search",
            headers={"X-API-KEY": key, "Content-Type": "application/json"},
            json={"q": cleaned_query, "num": max_results},
            timeout=timeout,
        ),
        extract_items=lambda body: body.get("organic", []),
        url_key="link",
        snippet_key="snippet",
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
    domains = _extract_domain_candidates(query.text, query.region)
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

    api_searches = {"brave": brave_search, "serper": serper_search}
    for name in providers:
        try:
            if name == "duckduckgo":
                results = _duckduckgo_search(resolved, max_results, safesearch, timeout)
            else:
                results = api_searches[name](resolved, max_results, timeout=timeout)
        except Exception as exc:
            logger.warning("%s search failed: %s", name, _describe_error(exc))
            continue
        if results:
            return results
    return []
