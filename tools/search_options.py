"""Resolve one search request from current application settings."""
import logging
import math
import os
from typing import TypedDict

from tools.search_ranking import DEFAULT_RANKING_PROFILE, DEFAULT_REGION

logger = logging.getLogger("crawllama")
DEFAULT_PROVIDERS = ("duckduckgo", "brave", "serper")
# SearXNG has no public default: it needs the address of an instance (SEARXNG_URL)
KNOWN_PROVIDERS = (*DEFAULT_PROVIDERS, "searxng")
DEFAULT_TIMEOUT = 10


class SearchOptions(TypedDict):
    max_results: int
    region: str
    safesearch: str
    ranking_profile: str
    providers: tuple[str, ...]
    timeout: float


def provider_order(primary: str, fallbacks: list[str] | tuple[str, ...]) -> tuple[str, ...]:
    """Validate all destinations before disclosing a query to the first one."""
    if not isinstance(fallbacks, (list, tuple)):
        raise ValueError("Expected a list of fallback providers")
    order = []
    for value in (primary, *fallbacks):
        name = value.strip().lower() if isinstance(value, str) else ""
        if name not in KNOWN_PROVIDERS:
            raise ValueError("Unknown web search provider")
        if name not in order:
            order.append(name)
    return tuple(order)


def _result_limit(value: object, default: int) -> int:
    """A positive number of results, also for hand-edited config ("10", null)."""
    if isinstance(value, str) and value.strip().isdecimal():
        value = int(value)
    return value if type(value) is int and value > 0 else default


def _text(value: object, default: str) -> str:
    return value.strip() if isinstance(value, str) and value.strip() else default


def search_options(config: dict, *, osint: bool = False) -> SearchOptions:
    """Read the current search preferences for a single call."""
    search = config.get("search", {})
    section = config.get("osint", {}) if osint else search
    profile = search.get("ranking_profile", "osint" if osint else DEFAULT_RANKING_PROFILE)
    try:
        providers = provider_order(
            search.get("provider", DEFAULT_PROVIDERS[0]),
            search.get("fallback_providers", DEFAULT_PROVIDERS[1:]),
        )
    except ValueError:
        logger.error("Invalid search provider configuration. Web search disabled for this request.")
        providers = ()
    timeout = search.get("timeout", DEFAULT_TIMEOUT)
    if type(timeout) not in (int, float) or timeout <= 0 or not math.isfinite(timeout):
        timeout = DEFAULT_TIMEOUT
    return {
        "max_results": _result_limit(section.get("max_results"), 25 if osint else 10),
        "region": _text(search.get("region"), DEFAULT_REGION),
        "safesearch": _text(section.get("safesearch"), "strict" if osint else "moderate"),
        "ranking_profile": section.get("ranking_profile", profile),
        "providers": providers,
        "timeout": timeout,
    }


# Searches of one request sent at the same time
MAX_PARALLEL_SEARCHES = 3
_API_KEY_VARIABLES = {"brave": "BRAVE_API_KEY", "serper": "SERPER_API_KEY"}


def search_workers(providers: tuple[str, ...]) -> int:
    """Parallel searches allowed for these providers.

    Providers with an API key enforce strict request rates (Brave's small plans
    allow one per second), so searches that may reach them stay sequential.
    """
    keyed = any(os.getenv(_API_KEY_VARIABLES.get(name, "")) for name in providers)
    return 1 if keyed else MAX_PARALLEL_SEARCHES
