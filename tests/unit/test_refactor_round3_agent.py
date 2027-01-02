"""Helpers introduced by the third refactoring round (agent core)."""
import pytest

from core.adaptive_hops import _contains_any_word
from core.agent.constants import (
    DEFAULT_CONTEXT_MAX_RESULTS,
    DEFAULT_MAX_SNIPPET_CHARS,
    DEFAULT_SESSION_MAX_RESULTS,
    compaction_limits,
    mentions_local_documents,
)
from core.hallu.detector import _SETTING_KEYS, DEFAULT_CONFIG, HallucinationDetector
from core.langgraph_agent import _marker_line, _parse_marker_flag, _parse_marker_score
from core.prompt_budget import default_response_reserve
from utils.patterns import keyword_regex, unique_by_url
from utils.text_cleaner import truncate_at_word


def test_unique_by_url_keeps_first_and_order():
    results = [{"url": "a"}, {"url": ""}, {"url": "b"}, {"url": "a", "x": 1}, {"url": None}, "junk"]
    assert list(unique_by_url(results)) == [{"url": "a"}, {"url": "b"}]


def test_unique_by_url_strip_compares_trimmed_urls():
    results = [{"url": " a "}, {"url": "a"}, {"url": "   "}]
    assert list(unique_by_url(results, strip=True)) == [{"url": " a "}]
    assert list(unique_by_url(results)) == results


@pytest.mark.parametrize(
    ("text", "limit", "rstrip", "expected"),
    [
        ("short", 10, False, "short"),
        ("one two three", 9, False, "one two..."),
        ("one two  three", 9, False, "one two ..."),
        ("one two  three", 9, True, "one two..."),
        ("abcdefghij", 5, False, "abcde..."),
    ],
)
def test_truncate_at_word(text, limit, rstrip, expected):
    assert truncate_at_word(text, limit, rstrip=rstrip) == expected


def test_keyword_regex_prefix_and_whole_word():
    assert keyword_regex(["rule"]).search("the rules")
    assert not keyword_regex(["list"]).search("english")
    assert not keyword_regex(["rule"], whole_word=True).search("the rules")
    assert keyword_regex(["a.b"], whole_word=True).search("x a.b y")
    assert not keyword_regex(["a.b"], whole_word=True).search("x aXb y")


def test_contains_any_word_handles_empty_and_multiword_phrases():
    assert not _contains_any_word("anything", [])
    assert _contains_any_word("An answer was Not Found here", ["not found"])
    assert not _contains_any_word("notfound", ["not found"])


def test_compaction_limits_defaults_and_overrides():
    assert compaction_limits({}) == {
        "session_max_results": DEFAULT_SESSION_MAX_RESULTS,
        "context_max_results": DEFAULT_CONTEXT_MAX_RESULTS,
        "max_snippet_chars": DEFAULT_MAX_SNIPPET_CHARS,
    }
    assert compaction_limits({"context_max_results": 2, "other": 1})["context_max_results"] == 2


def test_mentions_local_documents():
    assert mentions_local_documents("was steht in meinen dokumenten?")
    assert not mentions_local_documents("what is the weather")


def test_detector_settings_follow_defaults_and_updates():
    detector = HallucinationDetector({"hallucination_threshold": 0.9})
    for key in _SETTING_KEYS:
        expected = 0.9 if key == "hallucination_threshold" else DEFAULT_CONFIG[key]
        assert getattr(detector, key) == expected
    detector.update_config({"context_alignment_threshold": 0.1})
    assert detector.context_alignment_threshold == 0.1
    assert detector.hallucination_threshold == 0.9


@pytest.mark.parametrize(
    ("window", "cap", "expected"),
    [(8192, 4096, 1638), (8192, 1000, 1000), (1000, 4096, 256), (200, 4096, 200)],
)
def test_default_response_reserve(window, cap, expected):
    assert default_response_reserve(window, cap) == expected


def test_marker_line_and_parsers():
    text = "Complete: no\nconfidence: 85/100"
    assert _marker_line(text, "COMPLETE:") == " NO"
    assert _marker_line(text, "QUALITY:") is None
    assert _parse_marker_flag(text, "COMPLETE:", default=True) is False
    assert _parse_marker_flag(text, "QUALITY:", default=True) is True
    assert _parse_marker_score(text, "CONFIDENCE:", default=0.5) == 0.85
