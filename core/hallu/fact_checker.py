"""Fact checking against Wikipedia / web search for hallucination detection."""
import logging
import re
from difflib import SequenceMatcher
from typing import Any

from core.hallu.cache import LRUCache
from core.hallu.constants import FACT_CHECK_STOP_WORDS, WIKIPEDIA_SIMILARITY_THRESHOLD
from utils.parallel_search import parallel_map
from utils.wikimedia import wiki_best_match

logger = logging.getLogger("crawllama")

# Article lookups per claim, and lookups sent to Wikipedia at the same time
_TERMS_PER_CLAIM = 2
_PARALLEL_LOOKUPS = 5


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
        terms = [self._extract_key_terms(claim)[:_TERMS_PER_CLAIM] for claim in claims]
        entries = self._wikipedia_entries(list(dict.fromkeys(term for found in terms for term in found)))
        results = []
        for claim, found in zip(claims, terms, strict=True):
            articles = [entry for term in found if (entry := entries[term]) is not None]
            match = next((hit for entry in articles if (hit := self._match_cached_entry(claim, entry))), None)
            results.append(match or {**self._unverified_result(), "checked": bool(articles)})
        return results

    def _wikipedia_entries(self, terms: list[str]) -> dict[str, dict[str, Any] | None]:
        """Cached entries of *terms*; missing ones are fetched in parallel."""
        entries = {term: self.cache.get(term) for term in terms}
        missing = [term for term, entry in entries.items() if entry is None]
        if missing:
            fetched = parallel_map(self._fetch_wikipedia_entry, missing, max_workers=_PARALLEL_LOOKUPS)
            for term, entry in zip(missing, fetched, strict=True):
                entries[term] = entry
                if entry is not None:
                    self.cache.set(term, entry)
        return entries

    def _match_cached_entry(self, claim: str, cached: dict[str, Any]) -> dict[str, Any] | None:
        """Verify claim against a cached Wikipedia entry, if similar enough."""
        similarity = self._calculate_similarity(claim.lower(), cached["content"].lower())
        if similarity <= WIKIPEDIA_SIMILARITY_THRESHOLD:
            return None
        return self._verified_result(cached["title"], cached["url"], similarity)

    def _fetch_wikipedia_entry(self, term: str) -> dict[str, Any] | None:
        try:
            page = wiki_best_match(term, characters=300, timeout=self.wikipedia_timeout)
            if page and page.content and not page.disambiguation:
                return {"content": page.content[:300], "url": page.url, "title": page.title}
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
        """Extract key terms from text for fact checking."""
        # Extract words (letters of any alphabet, 3+ chars)
        words = re.findall(r'\b[^\W\d_]{3,}\b', text.lower())

        # Filter out stop words and get unique terms in text order, so that
        # equally long terms are picked the same way in every process
        key_terms = list(dict.fromkeys(word for word in words if word not in FACT_CHECK_STOP_WORDS))

        # Sort by length (longer terms often more specific)
        return sorted(key_terms, key=len, reverse=True)
    
    def _calculate_similarity(self, text1: str, text2: str) -> float:
        """Calculate text similarity score."""
        return SequenceMatcher(None, text1, text2).ratio()
