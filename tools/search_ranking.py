"""Result reranking and search-preference/region/profile resolution.

Pure helpers extracted from tools/web_search.py (no network, no DDGS)."""
import re

from utils.validators import host_matches_domain, url_host

NO_SEARCH_RESULTS = "No search results found."

# Defaults used when neither the config nor the query names a region/profile
DEFAULT_REGION = "de-de"
DEFAULT_RANKING_PROFILE = "balanced"


def _extract_inline_operator(query: str, operator: str) -> tuple[str | None, str]:
    """Extract operator value from query and return cleaned query."""
    pattern = rf"(?i)(?:^|\s){re.escape(operator)}:(?:\"([^\"]+)\"|([^\s]+))"
    match = re.search(pattern, query)
    if not match:
        return None, query

    value = (match.group(1) or match.group(2) or "").strip()
    cleaned = (query[:match.start()] + " " + query[match.end():]).strip()
    cleaned = " ".join(cleaned.split())
    return value or None, cleaned



COUNTRY_TO_REGION = {
    "de": "de-de", "deutschland": "de-de", "germany": "de-de",
    "us": "us-en", "usa": "us-en", "united-states": "us-en", "united_states": "us-en",
    "uk": "uk-en", "gb": "uk-en", "united-kingdom": "uk-en", "great-britain": "uk-en",
    "fr": "fr-fr", "france": "fr-fr",
    "es": "es-es", "spain": "es-es",
    "it": "it-it", "italy": "it-it",
    "nl": "nl-nl", "netherlands": "nl-nl",
    "pl": "pl-pl", "poland": "pl-pl",
    "pt": "pt-pt", "portugal": "pt-pt",
    "at": "at-de", "austria": "at-de",
    "ch": "ch-de", "switzerland": "ch-de",
    "be": "be-fr", "belgium": "be-fr",
    "ca": "ca-en", "canada": "ca-en",
    "au": "au-en", "australia": "au-en",
    "br": "br-pt", "brazil": "br-pt",
    "mx": "mx-es", "mexico": "mx-es",
    "jp": "jp-jp", "japan": "jp-jp",
    "kr": "kr-kr", "korea": "kr-kr",
    "cn": "cn-zh", "china": "cn-zh",
    "in": "in-en", "india": "in-en",
    "ru": "ru-ru", "russia": "ru-ru",
}

LANG_TO_REGION = {
    "de": "de-de",
    "en": "us-en",
    "fr": "fr-fr",
    "es": "es-es",
    "it": "it-it",
    "nl": "nl-nl",
    "pl": "pl-pl",
    "pt": "pt-pt",
    "ja": "jp-jp",
    "ko": "kr-kr",
    "zh": "cn-zh",
    "ru": "ru-ru",
}

RANKING_PROFILES = {
    "balanced": {
        "base_order": 1.0,
        "exact_title": 5.0,
        "exact_snippet": 2.5,
        "title_overlap": 1.0,
        "snippet_overlap": 0.4,
        "coverage": 1.5,
        "trust": 1.0,
    },
    "strict_factual": {
        "base_order": 0.8,
        "exact_title": 5.5,
        "exact_snippet": 2.0,
        "title_overlap": 1.2,
        "snippet_overlap": 0.25,
        "coverage": 1.8,
        "trust": 1.4,
    },
    "osint": {
        "base_order": 1.0,
        "exact_title": 6.0,
        "exact_snippet": 3.0,
        "title_overlap": 1.15,
        "snippet_overlap": 0.55,
        "coverage": 2.0,
        "trust": 0.75,
    },
}

# Operators count only at a word start: "zip:" and "website:" are no lookups
_OSINT_HINTS = re.compile(
    r"(?<![\w-])(?:email|phone|phonenumber|domain|ip|username|site|inurl|intext|intitle|filetype):"
)

# English hints are whole words ("law", not "lawn"). German ones also count
# inside compounds ("Grundgesetz").
_STRICT_FACTUAL_HINTS = re.compile(
    r"\b(?:official|governments?|regulations?|laws?|statistics?|reports?|whitepapers?|documentation"
    r"|specifications?|(?<!open[ -])sources?|citations?)\b"
    r"|studie|gesetz|verordnung|offiziell|quelle"
)


def _tokenize_query_text(text: str) -> list[str]:
    """Tokenize text for simple lexical relevance scoring."""
    # Unicode letters/digits: "[a-z0-9]" turned "München" into "nchen".
    return re.findall(r"[^\W_]{2,}", text.lower())


def _domain_trust_score(url: str) -> float:
    """Assign a lightweight trust prior based on TLD/domain patterns."""
    host = url_host(url)
    if not host:
        return 0.0

    score = 0.0
    if host.endswith(".gov") or host.endswith(".gov.uk"):
        score += 1.2
    if host.endswith(".edu"):
        score += 1.0
    if host.endswith(".org"):
        score += 0.5
    if host.startswith("www."):
        score += 0.05
    if host_matches_domain(host, "wikipedia.org"):
        score += 0.8
    if any(host_matches_domain(host, domain) for domain in _LOW_TRUST_DOMAINS) or _GAMBLING_HOST.search(host):
        score -= 1.0
    return score


# Social/video platforms and betting sites rank high for "who is the current X"
# with stale or speculative pages (the eval's chancellor question was answered
# from a TikTok tag page and a betting-odds page).
_LOW_TRUST_DOMAINS = (
    "tiktok.com", "instagram.com", "facebook.com", "pinterest.com", "x.com", "twitter.com",
)
_GAMBLING_HOST = re.compile(r"(?:^|[.-])(?:sportwetten|wetten|bet|betting|casino)(?:[.-]|$)")


def rerank_results(
    query: str,
    results: list[dict[str, str]],
    ranking_profile: str = DEFAULT_RANKING_PROFILE,
) -> list[dict[str, str]]:
    """Re-rank search results by lexical relevance and lightweight domain trust."""
    if not results:
        return results

    profile = RANKING_PROFILES.get((ranking_profile or DEFAULT_RANKING_PROFILE).lower(), RANKING_PROFILES[DEFAULT_RANKING_PROFILE])
    # Quotes mark a phrase for the search engine and never occur in a title
    normalized_query = " ".join((query or "").replace('"', " ").lower().split())
    query_token_set = set(_tokenize_query_text(normalized_query))

    ranked: list[tuple[float, dict[str, str]]] = []
    for idx, result in enumerate(results):
        title = (result.get("title") or "").lower()
        snippet = (result.get("snippet") or "").lower()
        url = result.get("url") or ""

        score = 0.0

        # Preserve original provider order as mild tie-breaker
        score += max(0.0, profile["base_order"] - idx * 0.03)

        # Exact phrase matches are strong signals
        if normalized_query and normalized_query in title:
            score += profile["exact_title"]
        if normalized_query and normalized_query in snippet:
            score += profile["exact_snippet"]

        # Token overlap (title weighted stronger than snippet)
        if query_token_set:
            title_tokens = set(_tokenize_query_text(title))
            snippet_tokens = set(_tokenize_query_text(snippet))
            score += len(query_token_set & title_tokens) * profile["title_overlap"]
            score += len(query_token_set & snippet_tokens) * profile["snippet_overlap"]

            # Coverage bonus if most query tokens appear anywhere
            coverage = len(query_token_set & (title_tokens | snippet_tokens)) / len(query_token_set)
            score += coverage * profile["coverage"]

        score += _domain_trust_score(url) * profile["trust"]

        ranked.append((score, result))

    ranked.sort(key=lambda item: item[0], reverse=True)
    return [item[1] for item in ranked]


def resolve_region_from_preferences(
    default_region: str = DEFAULT_REGION,
    region: str | None = None,
    country: str | None = None,
    lang: str | None = None,
) -> str:
    """Resolve DDGS region code from explicit region/country/lang preferences."""
    if region:
        normalized_region = region.strip().lower()
        if re.match(r"^[a-z]{2}-[a-z]{2}$", normalized_region):
            return normalized_region
        mapped_from_country = COUNTRY_TO_REGION.get(normalized_region)
        if mapped_from_country:
            return mapped_from_country

    if country:
        normalized_country = country.strip().lower().replace(" ", "-")
        mapped_from_country = COUNTRY_TO_REGION.get(normalized_country)
        if mapped_from_country:
            return mapped_from_country

    if lang:
        normalized_lang = lang.strip().lower()
        mapped_from_lang = LANG_TO_REGION.get(normalized_lang)
        if mapped_from_lang:
            return mapped_from_lang

    return default_region


def resolve_search_preferences(query: str, default_region: str = DEFAULT_REGION) -> tuple[str, str]:
    """
    Resolve query-level search preferences.

    Supports inline operators in plain search queries:
    - country:us / country:germany
    - lang:en
    - region:us-en

    Values that name no region stay in the query: "lang:python" is a search term.
    """
    cleaned_query = query.strip()
    hints: dict[str, str] = {}
    for operator in ("region", "country", "lang"):
        value, without_operator = _extract_inline_operator(cleaned_query, operator)
        if value and resolve_region_from_preferences("", **{operator: value}):
            hints[operator] = value
            cleaned_query = without_operator

    return strip_ranking_operators(cleaned_query), resolve_region_from_preferences(default_region, **hints)


def strip_ranking_operators(query: str) -> str:
    """Remove ``ranking:<profile>`` / ``profile:<profile>`` (known profiles only).

    They steer the local reranking and must not be sent to the search engine
    as search terms. Resolve the profile from the raw query first.
    """
    for operator in ("ranking", "profile"):
        value, cleaned = _extract_inline_operator(query, operator)
        if value and value.lower() in RANKING_PROFILES:
            query = cleaned
    return query


def resolve_query_settings(
    query: str, ranking_profile: str = DEFAULT_RANKING_PROFILE, default_region: str = DEFAULT_REGION
) -> tuple[str, str, str]:
    """Resolve ``(cleaned_query, region, ranking_profile)`` for a raw query.

    The profile is resolved from the RAW query: ``resolve_search_preferences``
    strips the ``ranking:``/``profile:`` operators it is read from.
    """
    effective_profile = resolve_ranking_profile(query, ranking_profile)
    cleaned_query, effective_region = resolve_search_preferences(query, default_region=default_region)
    return cleaned_query, effective_region, effective_profile


def resolve_ranking_profile(query: str, requested_profile: str = DEFAULT_RANKING_PROFILE) -> str:
    """
    Resolve ranking profile from config/inline operators/query intent.

    Supported explicit inline operators:
    - ranking:<profile>
    - profile:<profile>

    Automatic mode:
    - requested_profile in {"auto", "adaptive"}
    """
    effective_profile = (requested_profile or DEFAULT_RANKING_PROFILE).strip().lower()
    cleaned_query = (query or "").strip()

    ranking_hint, _ = _extract_inline_operator(cleaned_query, "ranking")
    profile_hint, _ = _extract_inline_operator(cleaned_query, "profile")
    explicit_profile = (ranking_hint or profile_hint or "").strip().lower()
    if explicit_profile in RANKING_PROFILES:
        return explicit_profile

    if effective_profile not in ("auto", "adaptive"):
        return effective_profile if effective_profile in RANKING_PROFILES else DEFAULT_RANKING_PROFILE

    lowered = cleaned_query.lower()
    if _OSINT_HINTS.search(lowered):
        return "osint"

    if _STRICT_FACTUAL_HINTS.search(lowered):
        return "strict_factual"

    return DEFAULT_RANKING_PROFILE
