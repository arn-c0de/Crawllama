"""Fact checking against Wikipedia / web search for hallucination detection."""
import logging
import re
from typing import Any

from core.hallu.cache import LRUCache
from core.hallu.constants import (
    FACT_CHECK_STOP_WORDS,
    GERMAN_SHARED_WORDS,
    GERMAN_STOP_WORDS,
    WIKIPEDIA_SUPPORT_THRESHOLD,
)
from utils.parallel_search import parallel_map
from utils.wikimedia import wiki_best_match

logger = logging.getLogger("crawllama")

# Article lookups per claim, and lookups sent to Wikipedia at the same time
_TERMS_PER_CLAIM = 2
_PARALLEL_LOOKUPS = 5
# The most the API returns. Dates and sizes are rarely in the first 300 characters.
_INTRODUCTION_CHARS = 1200

_IGNORED_WORDS = FACT_CHECK_STOP_WORDS | GERMAN_STOP_WORDS | GERMAN_SHARED_WORDS
_WORD = re.compile(r"[^\W\d_]{3,}")
# "Albert Einstein", "Eiffelturm": one or more capitalized words in a row
_NAME = re.compile(r"\b[^\W\d_a-zäöüß][^\W\d_]{2,}(?:[ -][^\W\d_a-zäöüß][^\W\d_]{2,}){0,3}\b")
_NUMBER = re.compile(r"\d+(?:[.,]\d+)*")
# Compared word beginning, so that "gebaut" and "Gebäude" differ but "Turms" and "Turm" agree
_STEM_CHARS = 5


def _language(claim: str) -> str:
    """Wikipedia language of a claim: German or English."""
    words = re.findall(r"[^\W\d_]+", claim.lower())
    german = sum(word in GERMAN_STOP_WORDS or any(char in "äöüß" for char in word) for word in words)
    english = sum(word in FACT_CHECK_STOP_WORDS - GERMAN_SHARED_WORDS for word in words)
    return "de" if german > english else "en"


def _stems(text: str) -> set[str]:
    return {word[:_STEM_CHARS] for word in _WORD.findall(text.lower()) if word not in _IGNORED_WORDS}


def _numbers(text: str) -> set[str]:
    """Numbers without thousands separators: "1.000" and "1,000" are the same."""
    return {re.sub(r"[.,](?=\d{3}\b)", "", number).replace(",", ".") for number in _NUMBER.findall(text)}


class FactChecker:
    """External fact-checking against knowledge sources."""
    
    def __init__(self, config: dict[str, Any]):
        """Initialize fact checker."""
        self.config = config
        self.wikipedia_enabled = config.get("wikipedia_check", True)
        self.web_search_enabled = config.get("web_search_check", False)
        self.wikipedia_timeout = config.get("wikipedia_timeout", 5.0)  # 5 seconds default timeout
        self.max_cache_size = config.get("max_cache_size", 100)  # Default: 100 entries
        self.cache = LRUCache(max_size=self.max_cache_size)

    def check_facts(self, claims: list[str]) -> list[dict[str, Any]]:
        """
        Verify factual claims against external sources.
        
        Args:
            claims: List of factual claims to verify
            
        Returns:
            List of fact-check results
        """
        results = []
        claims = [claim for claim in claims if len(claim.strip()) >= 10]  # Skip very short claims
        wikipedia = self._check_wikipedia(claims) if self.wikipedia_enabled else []

        for index, claim in enumerate(claims):
            result = {
                "claim": claim,
                "verified": False,
                "confidence": 0.0,
                "sources": [],
                "contradictions": [],
                # False if no source could actually compare the claim (library
                # missing, offline, timeout): unchecked, not refuted.
                "checked": False,
            }
            
            # Wikipedia fact check
            if self.wikipedia_enabled:
                self._merge_source_result(result, wikipedia[index])

            # Web search fact check (if enabled)
            if self.web_search_enabled:
                self._merge_source_result(result, self._check_web_search(claim))

            results.append(result)

        return results

    @staticmethod
    def _merge_source_result(result: dict[str, Any], source_result: dict[str, Any]) -> None:
        """Fold one source's verdict into the claim's combined result (in place)."""
        result["checked"] = result["checked"] or source_result.get("checked", False)
        result["sources"].extend(source_result["sources"])
        if source_result["verified"]:
            result["verified"] = True
            result["confidence"] = max(result["confidence"], source_result["confidence"])
    
    def _check_wikipedia(self, claims: list[str]) -> list[dict[str, Any]]:
        """Check all claims against Wikipedia, one result per claim.

        The articles for all terms of all claims are fetched together.
        """
        terms = [
            [(_language(claim), term) for term in self._extract_key_terms(claim)[:_TERMS_PER_CLAIM]] for claim in claims
        ]
        entries = self._wikipedia_entries(list(dict.fromkeys(term for found in terms for term in found)))
        results = []
        for claim, found in zip(claims, terms, strict=True):
            articles = [entry for term in found if (entry := entries[term]) is not None]
            match = next((hit for entry in articles if (hit := self._match_cached_entry(claim, entry))), None)
            results.append(match or {**self._unverified_result(), "checked": bool(articles)})
        return results

    def _wikipedia_entries(self, terms: list[tuple[str, str]]) -> dict[tuple[str, str], dict[str, Any] | None]:
        """Cached entries of ``(language, term)``; missing ones are fetched in parallel."""
        entries = {term: self.cache.get(":".join(term)) for term in terms}
        missing = [term for term, entry in entries.items() if entry is None]
        if missing:
            # One limit for all lookups: an answer must not wait through several timeouts
            fetched = parallel_map(
                self._fetch_wikipedia_entry, missing, max_workers=_PARALLEL_LOOKUPS, timeout=self.wikipedia_timeout,
            )
            for term, entry in zip(missing, fetched, strict=True):
                entries[term] = entry
                if entry is not None:
                    self.cache.set(":".join(term), entry)
        return entries

    def _match_cached_entry(self, claim: str, cached: dict[str, Any]) -> dict[str, Any] | None:
        """Verify claim against a cached Wikipedia entry, if it supports the claim."""
        support = self._support(claim, f"{cached['title']} {cached['content']}")
        if support < WIKIPEDIA_SUPPORT_THRESHOLD:
            return None
        return self._verified_result(cached["title"], cached["url"], support)

    def _fetch_wikipedia_entry(self, key: tuple[str, str]) -> dict[str, Any] | None:
        """Introduction of the article about a term; None if the best hit is about something else."""
        language, term = key
        try:
            page = wiki_best_match(
                term, lang=language, characters=_INTRODUCTION_CHARS, timeout=self.wikipedia_timeout,
            )
            if page and page.content and not page.disambiguation and _stems(term) & _stems(page.title):
                return {"content": page.content[:_INTRODUCTION_CHARS], "url": page.url, "title": page.title}
        except Exception as e:
            logger.debug("Wikipedia fact check failed (%s)", type(e).__name__)
        return None

    @staticmethod
    def _verified_result(title: str, url: str, similarity: float) -> dict[str, Any]:
        """Build a verified fact-check result with a single Wikipedia source."""
        return {
            "verified": True,
            "checked": True,
            "confidence": similarity,
            "sources": [{
                "type": "wikipedia",
                "title": title,
                "url": url,
                "similarity": similarity
            }]
        }

    @staticmethod
    def _unverified_result() -> dict[str, Any]:
        """Build an empty, unverified fact-check result."""
        return {"verified": False, "confidence": 0.0, "sources": []}
    
    def _check_web_search(self, claim: str) -> dict[str, Any]:
        """Check claim via web search (placeholder for integration)."""
        # Placeholder for web search integration
        # Could integrate with DuckDuckGo, Google Custom Search, etc.
        return self._unverified_result()

    def _extract_key_terms(self, text: str) -> list[str]:
        """Terms to look up, the most specific first: names, then the longest other words."""
        # Unique and in text order, so that equally long terms are picked the
        # same way in every process
        names = list(dict.fromkeys(filter(None, map(self._without_article, _NAME.findall(text)))))
        # A multi-word name says more than a single capitalized word, which in
        # German can be any noun.
        names.sort(key=lambda name: (len(_WORD.findall(name)), len(name)), reverse=True)
        if names:
            return names
        words = [word for word in _WORD.findall(text.lower()) if word not in _IGNORED_WORDS]
        return sorted(dict.fromkeys(words), key=len, reverse=True)

    @staticmethod
    def _without_article(name: str) -> str:
        """"Der Eiffelturm" at the start of a sentence is looked up as "Eiffelturm"."""
        while name and name.split()[0].lower() in _IGNORED_WORDS:
            name = name.partition(" ")[2]
        return name

    @staticmethod
    def _support(claim: str, article: str) -> float:
        """Share of the claim's words and numbers that the article contains.

        0 if it has numbers and none of them is in the article: then the same
        topic is no confirmation.
        """
        numbers = _numbers(claim)
        known_numbers = numbers & _numbers(article)
        words = _stems(claim)
        if numbers and not known_numbers or not (numbers or words):
            return 0.0
        return (len(words & _stems(article)) + len(known_numbers)) / (len(words) + len(numbers))
