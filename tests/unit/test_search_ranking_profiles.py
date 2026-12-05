"""Tests for adaptive ranking profile selection."""

from tools.web_search import resolve_ranking_profile


def test_resolve_ranking_profile_uses_explicit_profile_operator():
    query = "latest ai benchmark profile:strict_factual"
    assert resolve_ranking_profile(query, requested_profile="auto") == "strict_factual"


def test_resolve_ranking_profile_auto_osint():
    query = 'email:test@example.com site:github.com'
    assert resolve_ranking_profile(query, requested_profile="auto") == "osint"


def test_resolve_ranking_profile_auto_strict_factual():
    query = "official government statistics and source links for inflation"
    assert resolve_ranking_profile(query, requested_profile="auto") == "strict_factual"


def test_resolve_ranking_profile_auto_balanced_fallback():
    query = "best python web frameworks"
    assert resolve_ranking_profile(query, requested_profile="auto") == "balanced"



def test_low_trust_hosts_are_penalized():
    from tools.search_ranking import _domain_trust_score

    assert _domain_trust_score("https://www.tiktok.com/discover/x") < 0
    assert _domain_trust_score("https://sportwetten.bild.de/quoten") < 0
    assert _domain_trust_score("https://www.betway.com/") >= 0  # no whole-word "bet"
    assert _domain_trust_score("https://de.wikipedia.org/wiki/Bundeskanzler") > 0
    assert _domain_trust_score("https://www.alphabet.com/") >= 0
