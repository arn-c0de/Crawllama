"""Tests for the shared helpers extracted in utils/ and tools/."""
import warnings
from unittest.mock import Mock

import pytest
import requests

from tools import web_search
from utils import text_cleaner
from utils.async_utils import _fetch_result
from utils.redis_rate_limiter import _bucket_keys, _seconds_until
from utils.safe_fetch import ResponseTooLargeError, SafeFetcher
from utils.units import BYTES_PER_MB, bytes_to_mb, mb_to_bytes


def test_mb_conversions_round_trip():
    assert mb_to_bytes(1) == BYTES_PER_MB == 1024 * 1024
    assert mb_to_bytes(0.5) == 524288
    assert bytes_to_mb(mb_to_bytes(20)) == 20


def test_fetch_result_always_has_every_key():
    failed = _fetch_result("https://example.com", error="Timeout")
    assert failed == {
        "url": "https://example.com", "content": None, "status": None, "headers": {}, "error": "Timeout",
    }
    ok = _fetch_result("https://example.com", "body", 200, {"A": "b"})
    assert ok.keys() == failed.keys()
    assert ok["error"] is None and ok["headers"] == {"A": "b"}


def test_seconds_until_and_bucket_keys():
    assert _seconds_until(1.0, 0.5, 0.25) == 2.0
    assert _seconds_until(10, 10, 2.0) == 0.0
    assert _seconds_until(1.0, 0.0, 0.0) is None
    assert _bucket_keys("ratelimit:u:e") == ("ratelimit:u:e:tokens", "ratelimit:u:e:last_update")


def test_cut_at_word_boundary_respects_min_keep():
    assert text_cleaner._cut_at_word_boundary("hello big world", 12) == "hello big"
    # the only space lies before min_keep: keep the hard cut
    assert text_cleaner._cut_at_word_boundary("ab cdefghij", 8, min_keep=4) == "ab cdefg"
    assert text_cleaner._cut_at_word_boundary("nospaceshere", 5) == "nospa"


def test_truncate_by_chars_and_url_helpers_unchanged():
    cleaner = text_cleaner.TextCleaner()
    assert cleaner.truncate_by_chars("hello big world", 12) == "hello big..."
    assert cleaner.truncate_by_chars("short", 12) == "short"
    text = 'see https://a.example/x?y=1 and "http://b.example".'
    assert cleaner.extract_urls(text) == ["https://a.example/x?y=1", "http://b.example"]
    assert cleaner.remove_urls("go https://a.example/x now") == "go  now"


def test_deprecated_wrapper_warns_at_caller():
    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter("always")
        assert text_cleaner.clean_whitespace("a   b") == "a b"
    assert len(caught) == 1
    assert caught[0].category is DeprecationWarning
    assert str(caught[0].message) == (
        "clean_whitespace() is deprecated. Use get_text_cleaner().clean_whitespace() instead."
    )
    assert caught[0].filename == __file__


def test_content_length_check_uses_typed_error():
    fetcher = SafeFetcher(use_robots=False, use_rate_limiting=False, use_blacklist=False, use_proxy=False)
    too_large = Mock(headers={"Content-Length": str(2 * BYTES_PER_MB)})
    with pytest.raises(ResponseTooLargeError, match="exceeds maximum allowed size"):
        fetcher._check_content_length_header(too_large, 1)
    assert issubclass(ResponseTooLargeError, ValueError)
    # malformed and missing headers defer to the streamed size check
    fetcher._check_content_length_header(Mock(headers={"Content-Length": "abc"}), 1)
    fetcher._check_content_length_header(Mock(headers={}), 1)
    fetcher._check_content_length_header(Mock(headers={"Content-Length": "10"}), 1)


def test_fetch_failure_dispatch_updates_circuit_breaker():
    fetcher = SafeFetcher(use_robots=False, use_rate_limiting=False, use_blacklist=False, use_proxy=False)

    fetcher._handle_fetch_failure("timeout.example", requests.ConnectTimeout("slow"))
    assert "timeout.example" in fetcher.failed_domains
    assert "timeout.example" not in fetcher.permanent_failures

    fetcher._handle_fetch_failure("gone.example", requests.ConnectionError("Name or service not known"))
    assert "gone.example" in fetcher.permanent_failures

    not_found = requests.HTTPError(response=Mock(status_code=404))
    fetcher._handle_fetch_failure("page.example", not_found)
    assert "page.example" not in fetcher.failed_domains

    fetcher._handle_fetch_failure("busy.example", requests.HTTPError(response=Mock(status_code=503)))
    assert "busy.example" in fetcher.failed_domains

    fetcher._handle_fetch_failure("bug.example", RuntimeError("boom"))
    assert "bug.example" not in fetcher.failed_domains


def test_circuit_breaker_key_ignores_host_spelling_but_keeps_the_port():
    fetcher = SafeFetcher(use_robots=False, use_rate_limiting=False, use_blacklist=False, use_proxy=False)

    assert fetcher._get_domain("https://Example.COM./page") == "example.com"
    assert fetcher._get_domain("https://user:secret@example.com/") == "example.com"
    assert fetcher._get_domain("http://example.com:8080/") == "example.com:8080"
    assert fetcher._get_domain("http://[::1]:99/") == "[::1]:99"
    assert fetcher._get_domain("http://example.com:port/") == "example.com"


def _api_response(body):
    response = Mock(status_code=200)
    response.json.return_value = body
    return response


def test_brave_and_serper_share_pipeline(monkeypatch):
    calls = {}

    def fake_get(url, **kwargs):
        calls["get"] = (url, kwargs)
        return _api_response({"web": {"results": [
            {"title": "A", "url": "https://a.example/", "description": "first"},
            {"title": "B", "url": "https://b.example/", "description": "second"},
        ]}})

    def fake_post(url, **kwargs):
        calls["post"] = (url, kwargs)
        return _api_response({"organic": [{"title": "C", "link": "https://c.example/", "snippet": "third"}]})

    def fake_request(method, url, **kwargs):
        return {"GET": fake_get, "POST": fake_post}[method](url, **kwargs)

    monkeypatch.setattr(web_search, "request_provider", fake_request)
    monkeypatch.setattr(web_search, "filter_safe_urls", lambda urls: urls)

    brave = web_search.brave_search("python", max_results=1, api_key="bk")
    assert [r["url"] for r in brave] == ["https://a.example/"]
    url, kwargs = calls["get"]
    assert url == "https://api.search.brave.com/res/v1/web/search"
    assert kwargs == {
        "headers": {"Accept": "application/json", "X-Subscription-Token": "bk"},
        "params": {"q": "python", "count": 1},
        "timeout": 10,
    }

    serper = web_search.serper_search("python", max_results=3, api_key="sk")
    assert [(r["title"], r["url"], r["snippet"]) for r in serper] == [("C", "https://c.example/", "third")]
    url, kwargs = calls["post"]
    assert url == "https://google.serper.dev/search"
    assert kwargs == {
        "headers": {"X-API-KEY": "sk", "Content-Type": "application/json"},
        "json": {"q": "python", "num": 3},
        "timeout": 10,
    }


def test_api_search_requires_key_and_reraises(monkeypatch):
    monkeypatch.delenv("BRAVE_API_KEY", raising=False)
    with pytest.raises(ValueError, match="Brave API key not configured"):
        web_search.brave_search("python")

    def failing_post(method, url, **kwargs):
        raise requests.ConnectionError("down")

    monkeypatch.setattr(web_search, "request_provider", failing_post)
    with pytest.raises(requests.ConnectionError):
        web_search.serper_search("python", api_key="sk")
