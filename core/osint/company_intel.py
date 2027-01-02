"""Company intelligence module for firm-level OSINT workflows."""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Iterable
from functools import cached_property
from urllib.parse import urlparse

from tools.search_options import SearchOptions, search_options, search_workers
from tools.search_ranking import resolve_region_from_preferences
from tools.web_search import search_with_fallback
from utils.parallel_search import parallel_map
from utils.patterns import unique_by_url
from utils.sanitize import redact_urls_in_text, sanitize_url_for_reference
from utils.validators import host_matches_domain, url_host

CORPORATE_SUFFIXES = {
    "ag", "gmbh", "mbh", "se", "kg", "kgaa", "ug", "gbr",
    "inc", "llc", "ltd", "plc", "corp", "co", "company", "corporation",
    "s.a.", "sa", "n.v.", "nv", "oy", "ab", "spa", "srl"
}

# Suffixes that are also ordinary words ("Flüge ab Berlin", "day spa"): they
# only signal a company in their legal-form spelling after a capitalized name.
AMBIGUOUS_CORPORATE_SUFFIXES = {"ab", "se", "co", "sa", "spa", "oy", "company", "nv"}
_AMBIGUOUS_SUFFIX_RE = re.compile(r"\b([A-Z][\w&.-]*),?\s+(?:AB|SE|SA|Co\.|SpA|Oy|Company)(?!\w)")
# Undotted NV is also the US state ("Reno, NV", "Las Vegas NV"). Accept it
# only after a corporate acronym ("ASML NV"); the dotted N.V. is unambiguous.
_NV_SUFFIX_RE = re.compile(r"\b([A-Z]{2,})\s+NV\b")
# A legal form only names a company after a name: "Siemens AG", not "eine GmbH"
# or "what is an LLC" (questions ABOUT the legal form). "(" excludes code
# ("python inc() function").
_STRONG_SUFFIX_RE = re.compile(
    r"([\w&.-]+),?\s+(?:"
    + "|".join(re.escape(s) for s in sorted(CORPORATE_SUFFIXES - AMBIGUOUS_CORPORATE_SUFFIXES))
    + r")(?![\w(])",
    re.IGNORECASE,
)
# Words before a legal form that are not a company name
_NON_NAME_WORDS = {
    "a", "an", "the", "ein", "eine", "einer", "eines", "einen", "einem", "der", "die", "das",
    "den", "dem", "des", "zur", "zum", "und", "oder", "and", "or", "vs", "versus", "zwischen",
    "is", "ist", "sind", "what", "was", "wie", "how", "my", "mein", "meine", "meiner", "unsere",
    "your", "deine", "ihre", "als", "as", "of", "von", "für", "for", "über", "about", "in", "im",
    "per", "jede", "jeder", "every", "welche", "which", "rechtsform", "gesellschaftsform",
    "unternehmensform", "form", "legal", "gesellschaft", "type", "typ", "neue", "new",
}


def _names_a_company(match: re.Match) -> bool:
    """The word before the legal form is a plausible name, not an article etc."""
    return any(c.isalpha() for c in match[1]) and match[1].lower() not in _NON_NAME_WORDS

# More words that end the name when it is read backwards from the legal form
_NAME_STOP_WORDS = _NON_NAME_WORDS | {
    "wer", "wem", "wo", "wann", "warum", "who", "where", "when", "why", "does", "do", "did", "owns", "macht",
    "gehört", "gehören", "bei", "beim", "von", "vom", "at", "by", "with", "mit", "on", "to", "nach", "zu",
    "firma", "unternehmen", "company", "konzern", "ceo", "cfo", "cto", "coo", "vorstand", "vorstands",
    "geschäftsführer", "geschäftsführerin", "board", "infos", "info", "informationen",
    "information", "suche", "finde", "analysiere", "analyse", "recherchiere", "prüfe", "zeige", "erzähle",
}
# Rest of a combined legal form: "GmbH & Co. KG"
_LEGAL_FORM_TAIL_RE = re.compile(r"(?:\s*(?:&|und)\s*Co\b\.?)?(?:\s+KG(?:aA)?\b)?", re.IGNORECASE)
_QUOTES = "\"'`„“”‚‘’«»"
_EMBEDDED_LABEL_RE = re.compile(r"\b(?i:firma|unternehmens?|company)\s+(?=[A-ZÄÖÜ])")
_QUOTED_RE = re.compile(r"[\"„“”«»]([^\"„“”«»]+)[\"„“”«»]")


def _legal_form_match(text: str) -> re.Match | None:
    """First legal form in *text* that follows a plausible company name."""
    matches = [
        match for pattern in (_STRONG_SUFFIX_RE, _AMBIGUOUS_SUFFIX_RE, _NV_SUFFIX_RE)
        for match in pattern.finditer(text) if _names_a_company(match)
    ]
    return min(matches, key=lambda match: match.start(), default=None)


def _name_with_legal_form(text: str, *, labeled: bool) -> str:
    """The company name that ends in a legal form: "Was macht die Siemens AG?" -> "Siemens AG".

    Without a label such as "Firma" in front, a lower-case word also ends the name.
    """
    match = _legal_form_match(text)
    if match is None:
        return ""
    words = text[:match.start()].split()
    capitalized = not labeled and match[1][:1].isupper()
    start = len(words)
    while start > 0:
        word = words[start - 1]
        joins = word.lower() in {"&", "+", "und", "and"}
        if joins:
            # "Müller und Söhne GmbH", but not "ist und Siemens AG"
            if start < 2 or not words[start - 2][:1].isupper():
                break
        elif word[-1] in ",:;?!" or word.lower() in _NAME_STOP_WORDS or (capitalized and word[0].islower()):
            break
        start -= 1
    # Every part of the tail is optional, so this matches (at worst the empty string)
    tail = _LEGAL_FORM_TAIL_RE.match(text, match.end())
    end = tail.end() if tail else match.end()
    return " ".join([*words[start:], text[match.start():end]]).strip()

# File extensions that look like TLDs in URL paths ("/about/index.html")
_FILE_EXTENSIONS = {"html", "htm", "php", "asp", "aspx", "jsp", "pdf", "jpg", "jpeg", "png", "gif",
                    "svg", "js", "css", "xml", "json", "txt", "zip", "cgi"}
# Second-level labels under which the company name is one label further left
_SECOND_LEVEL_LABELS = {"co", "com", "org", "net", "ac", "gov", "or", "ne"}

# Regex alternations shared by intent detection and company-name extraction
_ACTION_VERBS = "analysiere|analyse|prüfe|recherchiere|suche|finde|investigate|analyze|research"
_COMPANY_WORD_LIST = ("firma", "unternehmen", "company")
_COMPANY_WORDS = "|".join(_COMPANY_WORD_LIST)
_INLINE_OPERATORS = "country|region|lang"

COMPANY_ACTION_PATTERNS = (
    rf"^(?:{_ACTION_VERBS})\s+(?:die\s+|das\s+|den\s+|the\s+)?(?:{_COMPANY_WORDS})\b",
    rf"^(?:{_COMPANY_WORDS})\s+",
)

GENERIC_PLATFORM_DOMAINS = {
    "linkedin.com", "wikipedia.org", "crunchbase.com", "reuters.com", "bloomberg.com",
    "x.com", "twitter.com", "instagram.com", "facebook.com", "youtube.com",
    "reddit.com", "github.com", "glassdoor.com", "indeed.com",
}

# Financial news / market data sites – useful as sources but should NOT
# be used to derive leadership names (they publish news about executives,
# not verified org-chart data).
FINANCIAL_NEWS_DOMAINS = {
    "marketscreener.com", "finanznachrichten.de", "handelsblatt.com",
    "boerse.de", "boerse-online.de", "finanzen.net", "wallstreet-online.de",
    "aktiencheck.de", "4-traders.com", "boersennews.de", "comdirect.de",
    "onvista.de", "seeking-alpha.com", "seekingalpha.com", "fool.com",
    "motleyfool.com", "nasdaq.com", "marketwatch.com", "finance.yahoo.com",
    "investing.com", "thestreet.com", "benzinga.com", "zacks.com",
}

RISK_TERMS = {
    "lawsuit", "litigation", "fine", "penalty", "sanction", "investigation",
    "breach", "data leak", "fraud", "insolvency", "bankruptcy", "compliance",
    "whistleblower", "kartell", "geldstrafe", "sanktion", "ermittlung"
}
LEADERSHIP_TERMS = {
    "ceo", "cfo", "cto", "coo", "chairman", "chairwoman", "vorstand",
    "geschäftsführer", "geschäftsführerin", "management", "executive",
}
STRUCTURE_TERMS = {
    "subsidiary", "subsidiaries", "holding", "group", "tochter",
    "tochtergesellschaft", "tochtergesellschaften", "beteiligung", "ownership",
}

# Business directory and aggregator sites – not company official domains.
GENERIC_BUSINESS_DIRECTORIES = {
    "implisense.com", "kompany.de", "meinestadt.de", "northdata.de",
    "opencorporates.com", "firmenwissen.de", "creditreform.de", "dnb.com",
    "zoominfo.com", "gelbeseiten.de", "handelsregister.de", "unternehmensregister.de",
    "ebra.de", "moneyhouse.de", "bizapedia.com", "gleif.org",
    "creditsafe.com", "automa.net", "electronicspecifier.com",
    "sur.ly", "redirect.ly",
}

# Generic words that should not count as company identifiers.
_GENERIC_NAME_WORDS = {
    "system", "systems", "group", "holding", "services", "solutions",
    "global", "international", "management", "digital", "tech", "technologies",
}

# Categories to retry via the likely official domain when the initial
# specialized searches return no results for them.
DOMAIN_FALLBACK_CATEGORIES = ("business", "leadership", "structure", "risk")

# Search terms of the site-restricted fallback query per category; unknown
# categories use the risk terms.
_DOMAIN_FALLBACK_TERMS = {
    "business": "about products services solutions",
    "leadership": "CEO CFO Vorstand executive team",
    "structure": "subsidiaries holding Tochtergesellschaften",
    "risk": "lawsuit fine sanction compliance",
}

# Terms a result must mention to count for a category; categories without an
# entry (profile, business) accept every result.
_CATEGORY_RELEVANCE_TERMS = {
    "leadership": LEADERSHIP_TERMS,
    "structure": STRUCTURE_TERMS,
    "risk": RISK_TERMS,
}

_BUSINESS_TERMS = {
    "produces", "provides", "manufactures", "develops", "offers", "specializes",
    "focuses", "delivers", "solutions", "products", "services", "herstellt",
    "bietet", "entwickelt", "spezialisiert", "produziert", "liefert",
}
# Terms that also occur inside unrelated words: define, factory, cookie, withholding
_BOUNDED_TERMS = {
    "fine": re.compile(r"\bfine[sd]?\b"),
    "holding": re.compile(r"(?<!with)holding"),
    **{role: re.compile(rf"\b{role}s?\b") for role in ("ceo", "cfo", "cto", "coo")},
}
_STRUCTURE_SIGNAL_TERMS = ("subsidiary", "holding", "group", "tochter", "beteiligung", "ownership")

# A leadership role ("Name, Title" / "Title Name" snippets)
_ROLE_RE = re.compile(
    r"\b(CEO|CFO|CTO|COO|President|Chair(?:man|woman)?|Vorstand(?:svorsitzende(?:r|n)?)?|Geschäftsführer(?:in)?)\b",
    re.IGNORECASE,
)
# A person name near the role (Firstname Lastname)
_PERSON_NAME_RE = re.compile(r"[A-ZÄÖÜ][a-zäöü]+\s+[A-ZÄÖÜ][a-zäöü]+")

# Common official TLDs, preferred to break ties between candidate domains
_PREFERRED_TLDS = {"com", "de", "net", "org", "eu", "io"}

# Report sections: (result key, heading, max entries, line shown when empty)
_REPORT_SECTIONS = (
    ("business_signals", "Business Description", 4, "No business description found."),
    ("leadership_signals", "Leadership", 6, "No leadership information found."),
    ("structure_signals", "Structure Signals", 6, "No strong structure signals found."),
    ("risk_signals", "Risk Signals", 6, "No strong risk signals found."),
)
# Source categories in the order the report lists them
_REPORT_SOURCE_CATEGORIES = ("profile", "business", "leadership", "structure", "risk")
_MAX_REPORT_SOURCES = 10
_MAX_LOW_VALUE_SOURCES = 3
_REPORT_SNIPPET_CHARS = 180
_LEADERSHIP_SNIPPET_CHARS = 180
_NAME_PART_STRIP_CHARS = ".,&;:?!" + _QUOTES
_MIN_NAME_PART_CHARS = 3


def _alnum(text: str) -> str:
    """*text* without everything but lower-case ASCII letters and digits."""
    return re.sub(r"[^a-z0-9]", "", text)


def _spellings(text: str) -> set[str]:
    """*text* as it may appear in a domain: "müller" -> {"mueller", "muller"}."""
    lower = text.lower().replace("ß", "ss")
    written_out = lower.replace("ä", "ae").replace("ö", "oe").replace("ü", "ue")
    return {_alnum(unicodedata.normalize("NFKD", form)) for form in (written_out, lower)} - {""}


def _mentions_any(lowered: str, terms: Iterable[str]) -> bool:
    """True if the lower-cased text contains one of *terms*.

    Substrings count, for compounds ("Kartellstrafe", "Konzernvorstand"), except
    for the terms in ``_BOUNDED_TERMS``.
    """
    return any(
        _BOUNDED_TERMS[term].search(lowered) if term in _BOUNDED_TERMS else term in lowered for term in terms
    )


def _registrable_label(parts: list[str]) -> str:
    """Name label of a host: "examplecorp" for www.examplecorp.de / shop.examplecorp.co.uk."""
    if len(parts) < 2:
        return parts[0] if parts else ""
    if len(parts) >= 3 and parts[-2] in _SECOND_LEVEL_LABELS:
        return parts[-3]
    return parts[-2]


class CompanyIntelligence:
    """Aggregates company-level OSINT from existing search and intel modules."""

    def __init__(self, config: dict | None = None):
        self.config = config or {}

    @cached_property
    def domain_intelligence(self):
        from core.osint.domain_intel import DomainIntelligence

        return DomainIntelligence()

    @staticmethod
    def is_company_intent(query: str) -> bool:
        query = (query or "").strip()
        if not query:
            return False

        lower = query.lower()
        # Strong explicit company-action patterns.
        if any(re.search(pattern, lower) for pattern in COMPANY_ACTION_PATTERNS):
            return True

        # Strong legal/corporate suffix signals.
        if any(_names_a_company(m) for pattern in (_STRONG_SUFFIX_RE, _AMBIGUOUS_SUFFIX_RE, _NV_SUFFIX_RE)
               for m in pattern.finditer(query)):
            return True

        # Board/ownership structure words with an explicit company mention.
        has_company_word = any(word in lower for word in _COMPANY_WORD_LIST)
        has_structure_word = any(word in lower for word in {"vorstand", "board", "ownership", "holding", "subsidiary", "struktur"})
        return has_company_word and has_structure_word

    @staticmethod
    def extract_company_name(query: str) -> str:
        text = (query or "").strip()
        if not text.strip(_QUOTES):
            return ""
        original = text

        text = re.sub(
            rf"^(?:{_ACTION_VERBS})\s+",
            "",
            text,
            flags=re.IGNORECASE,
        )
        # Strip German/English prepositions left after action verbs (e.g. "suche nach X").
        text = re.sub(r"^(?:nach|über|zu|für|von|über|an|bei|about|for|on)\s+", "", text, flags=re.IGNORECASE)
        text = re.sub(r"^(?:die|das|den|der|dem|the)\s+", "", text, flags=re.IGNORECASE)
        # Compound labels first ("Unternehmensanalyse: X", "Firmeninformationen zu X",
        # "Company profile: X"), then the bare words - with a word boundary, so
        # "Unternehmensanalyse" is never cut to "sanalyse".
        text = re.sub(
            r"^(?:firmen|firma|unternehmens|company)\w*(?:\s+\w+)?\s*:\s*", "", text, flags=re.IGNORECASE
        )
        text = re.sub(
            r"^(?:firmen|unternehmens)\w+\s+(?:zu|über|von|für|zur|zum)\s+", "", text, flags=re.IGNORECASE
        )
        text = re.sub(rf"^(?:{_COMPANY_WORDS})\b\s*:?\s*", "", text, flags=re.IGNORECASE)
        text = re.sub(
            r"^(?:info\w*|details|daten|data|profil\w*)\s+(?:about|on|for|of|zu|zur|zum|über|von|für)\s+",
            "", text, flags=re.IGNORECASE,
        )
        text = re.sub(rf"\b(?:{_INLINE_OPERATORS}):[^\s]+", "", text, flags=re.IGNORECASE).strip()

        for quoted in _QUOTED_RE.finditer(text):
            before = text[:quoted.start()].split()
            # Other quoted words ('Siemens AG "Vorstand"') are not the name
            if not before or before[-1].lower().strip(":") in _COMPANY_WORD_LIST or _legal_form_match(quoted[1]):
                return quoted[1].strip(" ,.:;")
        text = text.strip(_QUOTES + " ")

        name = _name_with_legal_form(text, labeled=text != original)
        if name:
            return name.strip(_QUOTES + " ,:;")
        # "Wer ist im Vorstand der Firma Bosch?"
        embedded = _EMBEDDED_LABEL_RE.search(text)
        if embedded:
            text = text[embedded.end():]

        split_pattern = (
            r"\b(vorstand|management|board|ownership|eigentum|struktur|structure|"
            r"subsidiaries|tochter|risiken|risks|compliance|daten|details|info)\b"
        )
        parts = re.split(split_pattern, text, maxsplit=1, flags=re.IGNORECASE)
        return parts[0].strip(_QUOTES + " ,.:;?!")

    def analyze_company(self, query: str) -> dict:
        company_name = self.extract_company_name(query)
        if not company_name:
            return {"error": "No company name could be extracted from query."}

        search_params = self._build_search_params(query)
        name_parts = self._company_name_parts(company_name)

        unanswered: set[str] = set()
        categorized_sources, all_sources = self._run_discovery_searches(
            company_name, name_parts, search_params, unanswered
        )

        domains = self._extract_domains(all_sources)
        likely_domain = self._pick_likely_company_domain(company_name, domains)

        if likely_domain:
            self._run_domain_fallback_searches(
                company_name, name_parts, likely_domain,
                categorized_sources, all_sources, search_params,
            )

        domain_intel = self.domain_intelligence.analyze_domain(likely_domain) if likely_domain else {}

        return {
            "query": query,
            "company_name": company_name,
            "official_domain": likely_domain,
            "domains": domains,
            "business_signals": self._extract_business_signals(all_sources, company_name),
            "leadership_signals": self._extract_leadership(all_sources, company_name),
            "structure_signals": self._extract_structure_signals(all_sources, company_name),
            "risk_signals": self._extract_risk_signals(all_sources, company_name),
            "sources_by_category": categorized_sources,
            # An empty reply can also be a refused search: ddgs reports both alike
            "categories_without_results": sorted(unanswered),
            "source_count": len({src.get("url", "") for src in all_sources if src.get("url", "")}),
            "domain_intelligence": domain_intel,
        }

    def analyze(self, target: str) -> dict:
        """IntelModule entry point."""
        return self.analyze_company(target)

    def format(self, result: dict) -> str:
        """IntelModule report."""
        return self.format_report(result)

    def _build_search_params(self, query: str) -> SearchOptions:
        """Company discovery limits the number of sources for each category."""
        options = search_options(self.config, osint=True)
        context_limit = self.config.get("osint", {}).get("context_max_results", 6)
        options["max_results"] = min(max(5, context_limit), 10)
        options["region"] = resolve_region_from_preferences(
            default_region=options["region"],
            region=self._extract_inline_operator(query, "region"),
            country=self._extract_inline_operator(query, "country"),
            lang=self._extract_inline_operator(query, "lang"),
        )
        return options

    def _search(self, search_query: str, search_params: SearchOptions) -> list[dict]:
        return search_with_fallback(search_query, **search_params) or []

    def _search_all(self, queries: list[str], search_params: SearchOptions) -> list[list[dict]]:
        """Run independent searches in parallel; results keep the order of *queries*."""
        return parallel_map(
            lambda query: self._search(query, search_params), queries,
            max_workers=search_workers(search_params["providers"]),
        )

    def _run_discovery_searches(self, company_name, name_parts, search_params, unanswered: set[str] | None = None):
        """Run the per-category discovery searches and collect filtered sources.

        Categories whose search returned nothing at all are added to *unanswered*.
        """
        safe_company_name = self._escape_search_term(company_name)
        # Query specialized categories first so category labels remain informative
        # even when result URLs overlap across categories.
        discovery_queries = {
            "leadership": f'"{safe_company_name}" CEO OR CFO OR Vorstand OR Geschäftsführer executive team',
            "structure": f'"{safe_company_name}" subsidiaries OR holding OR Tochtergesellschaften',
            "risk": f'"{safe_company_name}" lawsuit OR fine OR sanction OR compliance',
            "profile": f'"{safe_company_name}" about us products services what we do',
            "business": f'"{safe_company_name}" Geschäftsfeld products services solutions was macht',
        }

        categorized_sources: dict[str, list[dict]] = {}
        all_sources: list[dict] = []

        replies = self._search_all(list(discovery_queries.values()), search_params)
        for category, results in zip(discovery_queries, replies, strict=True):
            if not results and unanswered is not None:
                unanswered.add(category)
            category_results = self._accept_sources(category, results, name_parts, set())
            all_sources.extend(category_results)
            categorized_sources[category] = category_results

        return categorized_sources, all_sources

    def _build_relevant_source(self, category, item, name_parts, seen_urls, required_domain=None):
        """Validate one search result and return a source dict, or None to skip it.

        Adds accepted URLs to seen_urls. With required_domain set, results from
        other domains are rejected (used by the domain-fallback searches).
        """
        url = item.get("url", "").strip()
        if not url or url in seen_urls:
            return None
        if required_domain is not None and not self._url_matches_domain(url, required_domain):
            return None
        title = item.get("title", "No title")
        snippet = item.get("snippet", "")
        # Drop results that have no relation to the target company.
        combined = f"{title} {snippet} {url}"
        if name_parts and not self._text_contains_company(combined, name_parts):
            return None
        if category != "profile" and self._is_low_value_source(url):
            return None
        if not self._is_category_relevant(category, combined):
            return None
        seen_urls.add(url)
        return {"category": category, "title": title, "url": url, "snippet": snippet}

    def _run_domain_fallback_searches(
        self, company_name, name_parts, likely_domain,
        categorized_sources, all_sources, search_params,
    ) -> None:
        """For empty categories, retry searches restricted to the likely official domain."""
        safe_company_name = self._escape_search_term(company_name)
        empty = [category for category in DOMAIN_FALLBACK_CATEGORIES if not categorized_sources.get(category)]
        replies = self._search_all(
            [self._build_domain_fallback_query(category, likely_domain, safe_company_name) for category in empty],
            search_params,
        )
        for category, fallback_results in zip(empty, replies, strict=True):
            seen_urls_in_category = {src.get("url", "") for src in categorized_sources.get(category, [])}
            accepted = self._accept_sources(
                category, fallback_results, name_parts, seen_urls_in_category,
                required_domain=likely_domain,
            )
            if accepted:
                categorized_sources.setdefault(category, []).extend(accepted)
                all_sources.extend(accepted)

    def _accept_sources(
        self, category: str, results: list, name_parts, seen_urls: set[str], required_domain: str | None = None,
    ) -> list[dict]:
        """Relevant, not yet seen search results of a category as source dicts."""
        sources = []
        for item in results:
            source = self._build_relevant_source(
                category, item, name_parts, seen_urls, required_domain=required_domain,
            )
            if source is not None:
                sources.append(source)
        return sources

    def format_report(self, data: dict, *, sources: list[dict] | None = None) -> str:
        if data.get("error"):
            return f"⚠️ Company intelligence failed: {data['error']}"

        lines = [
            "## Company Intelligence",
            "",
            f"- **Company:** {data.get('company_name', 'Unknown')}",
            f"- **Source Count:** {data.get('source_count', 0)}",
        ]

        if data.get("official_domain"):
            lines.append(f"- **Likely Official Domain:** {data['official_domain']}")

        for key, heading, max_entries, empty_line in _REPORT_SECTIONS:
            entries = data.get(key, [])
            lines.append(f"\n### {heading}")
            if entries:
                lines.extend(f"- {entry}" for entry in entries[:max_entries])
            elif key.removesuffix("_signals") in data.get("categories_without_results", ()):
                lines.append("- ❔ Not assessed: the search returned no results or was refused.")
            else:
                lines.append(f"- {empty_line}")

        if sources is None:
            sources = self.report_sources(data)
        lines.extend(self._format_source_lines(sources))

        return "\n".join(lines)

    def report_sources(self, data: dict) -> list[dict]:
        """Determine the exact ordered references shared by the report and session."""
        by_category = data.get("sources_by_category", {})
        sources = list(unique_by_url(
            {**src, "category": category}
            for category in _REPORT_SOURCE_CATEGORIES
            for src in by_category.get(category, []) if isinstance(src, dict)
        ))
        preferred = [src for src in sources if not self._is_low_value_source(src["url"])]
        return preferred[:_MAX_REPORT_SOURCES] or sources[:_MAX_LOW_VALUE_SOURCES]

    @staticmethod
    def _format_source_lines(sources: list[dict]) -> list[str]:
        if not sources:
            return []
        lines = ["\n### Sources"]
        for idx, src in enumerate(sources, 1):
            snippet = redact_urls_in_text(src.get("snippet", "").strip(), for_sharing=True)
            title = redact_urls_in_text(str(src.get("title") or "No title"), for_sharing=True)
            lines.append(f"{idx}. **[{src.get('category', '')}] {title}**")
            lines.append(f"   {sanitize_url_for_reference(src.get('url', ''))}")
            if snippet:
                lines.append(f"   {snippet[:_REPORT_SNIPPET_CHARS]}")
        return lines

    @staticmethod
    def _company_name_parts(company_name: str) -> list[str]:
        """Return significant words from the company name for text relevance checks."""
        lower = company_name.lower()
        for suffix in CORPORATE_SUFFIXES:
            lower = re.sub(rf"(?<!\w){re.escape(suffix)}(?!\w)\.?", "", lower)
        words = [
            word for word in (w.strip(_NAME_PART_STRIP_CHARS) for w in lower.split())
            if len(word) >= _MIN_NAME_PART_CHARS
        ]
        # Generic words only count when nothing else is left.
        parts = [word for word in words if word not in _GENERIC_NAME_WORDS] or words
        return parts or [company_name.lower()[:30]]

    @staticmethod
    def _text_contains_company(text: str, name_parts: list[str]) -> bool:
        lower_text = text.lower()
        return any(part in lower_text for part in name_parts)

    # Pattern to find an embedded domain in a URL path (e.g. sur.ly/i/examplecorp.de/).
    _EMBEDDED_DOMAIN_RE = re.compile(
        r'(?:/|=)([a-z0-9][a-z0-9-]{1,62}\.[a-z]{2,6})(?:/|$|#|\?|&)', re.IGNORECASE
    )
    # Pattern to detect a domain at the start of a page title (e.g. "examplecorp.de - ...").
    _TITLE_DOMAIN_RE = re.compile(
        r'^([a-z0-9][a-z0-9.-]{1,62}\.[a-z]{2,6})\s*[-–|]', re.IGNORECASE
    )

    def _extract_domains(self, sources: list[dict]) -> list[str]:
        """Extract candidate domains from source URLs and titles."""
        domains: set[str] = set()
        for src in sources:
            url = src.get("url", "")
            title = src.get("title", "")

            parsed = urlparse(url)
            host = self._extract_host(url)
            if host:
                domains.add(host)

            # Extract embedded domain from proxy/redirect URLs (e.g. sur.ly/i/examplecorp.de/).
            path_match = self._EMBEDDED_DOMAIN_RE.search(parsed.path + "?" + parsed.query)
            if path_match and path_match.group(1).rsplit(".", 1)[-1].lower() not in _FILE_EXTENSIONS:
                domains.add(path_match.group(1).lower())

            # Extract domain from title prefix (e.g. "examplecorp.de - Official Site").
            title_match = self._TITLE_DOMAIN_RE.match(title)
            if title_match:
                domains.add(title_match.group(1).lower())

        return sorted(domains)

    def _pick_likely_company_domain(self, company_name: str, domains: list[str]) -> str:
        if not domains:
            return ""

        words = [
            word for word in company_name.lower().split()
            if word.strip(_NAME_PART_STRIP_CHARS) not in CORPORATE_SUFFIXES and word not in CORPORATE_SUFFIXES
        ]
        names = _spellings("".join(words))
        # Single words also identify the company ("Robert Bosch" -> bosch.com)
        name_words = {
            spelling for word in words if word not in _GENERIC_NAME_WORDS
            for spelling in _spellings(word) if len(spelling) >= _MIN_NAME_PART_CHARS
        }
        all_generic = GENERIC_PLATFORM_DOMAINS | GENERIC_BUSINESS_DIRECTORIES

        def match_rank(domain: str) -> tuple:
            """Name match first, then a common TLD and the shortest host (no "press." etc.)."""
            parts = domain.lower().split(".")
            labels = _spellings(_registrable_label(parts))
            if labels & names:
                match = 3
            elif self._host_in_set(domain, all_generic):
                match = 0
            elif any(len(name) >= 4 and label.startswith(name) for name in names for label in labels):
                match = 2
            elif labels & name_words or any(
                len(label) >= _MIN_NAME_PART_CHARS and name.startswith(label) for name in names for label in labels
            ):
                match = 1
            else:
                match = 0
            return match, parts[-1] in _PREFERRED_TLDS, -len(parts)

        # Without the company name in it, a domain is just some page about the company
        best = max(domains, key=match_rank)
        return best if match_rank(best)[0] else ""

    def _extract_business_signals(self, sources: list[dict], company_name: str = "") -> list[str]:
        """Extract what the company does from profile/business category sources."""
        business_sources = [s for s in sources if s.get("category") in ("profile", "business")]
        return self._extract_signals(business_sources, _BUSINESS_TERMS, company_name, max_len=200)

    def _extract_leadership(self, sources: list[dict], company_name: str = "") -> list[str]:
        name_parts = self._company_name_parts(company_name) if company_name else []
        matches: list[tuple[int, str]] = []
        for source in sources:
            url = source.get("url", "")
            # Skip financial/market news sites — they report about executives, not org-chart data
            host = self._extract_host(url)
            if self._host_in_set(host, FINANCIAL_NEWS_DOMAINS):
                continue
            text = f"{source.get('title', '')} {source.get('snippet', '')}"
            if not _ROLE_RE.search(text):
                continue
            if name_parts and not self._text_contains_company(text, name_parts):
                continue
            # Prefer snippets that also contain a person name
            has_name = bool(_PERSON_NAME_RE.search(text))
            matches.append((0 if has_name else 1, text[:_LEADERSHIP_SNIPPET_CHARS].strip()))
        # Sort: entries with actual names first
        matches.sort(key=lambda x: x[0])
        return self._deduplicate_preserve_order([m[1] for m in matches])

    def _extract_structure_signals(self, sources: list[dict], company_name: str = "") -> list[str]:
        return self._extract_signals(sources, _STRUCTURE_SIGNAL_TERMS, company_name, max_len=160)

    def _extract_risk_signals(self, sources: list[dict], company_name: str = "") -> list[str]:
        return self._extract_signals(sources, RISK_TERMS, company_name, max_len=160)

    def _extract_signals(
        self,
        sources: list[dict],
        terms: Iterable[str],
        company_name: str,
        max_len: int,
    ) -> list[str]:
        """Snippets that mention one of ``terms`` and (if given) the company.

        Shared loop of the business/structure/risk extractors; returns
        de-duplicated "title snippet" texts truncated to ``max_len``.
        """
        name_parts = self._company_name_parts(company_name) if company_name else []
        signals = []
        for source in sources:
            text = f"{source.get('title', '')} {source.get('snippet', '')}"
            lowered = text.lower()
            if not _mentions_any(lowered, terms):
                continue
            if name_parts and not self._text_contains_company(text, name_parts):
                continue
            signals.append(text[:max_len].strip())
        return self._deduplicate_preserve_order(signals)

    def _deduplicate_preserve_order(self, values: list[str]) -> list[str]:
        seen = set()
        deduped = []
        for value in values:
            normalized = value.lower()
            if normalized in seen:
                continue
            seen.add(normalized)
            deduped.append(value)
        return deduped

    def _extract_inline_operator(self, query: str, operator: str) -> str:
        match = re.search(rf"(?:^|\s){re.escape(operator)}:([^\s]+)", query, re.IGNORECASE)
        return match.group(1).strip() if match else ""

    def _build_domain_fallback_query(self, category: str, domain: str, company_name: str) -> str:
        terms = _DOMAIN_FALLBACK_TERMS.get(category, _DOMAIN_FALLBACK_TERMS["risk"])
        return f'site:{domain} "{company_name}" {terms}'

    def _is_category_relevant(self, category: str, text: str) -> bool:
        terms = _CATEGORY_RELEVANCE_TERMS.get(category)
        if terms is None:
            return True
        return _mentions_any(text.lower(), terms)

    def _is_low_value_source(self, url: str) -> bool:
        host = self._extract_host(url)
        if not host:
            return False
        return self._host_in_set(host, GENERIC_BUSINESS_DIRECTORIES)

    @staticmethod
    def _extract_host(url: str) -> str:
        return url_host(url).removeprefix("www.")

    @staticmethod
    def _host_in_set(host: str, domains) -> bool:
        """True if host equals or is a subdomain of any domain in the set."""
        return any(host_matches_domain(host, d) for d in domains)

    def _url_matches_domain(self, url: str, domain: str) -> bool:
        target = (domain or "").lower().strip().removeprefix("www.")
        return host_matches_domain(self._extract_host(url), target)

    def _escape_search_term(self, value: str) -> str:
        return re.sub(r'["`]+', " ", value).strip()
