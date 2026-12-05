from io import BytesIO
from unittest.mock import Mock

import pytest
import requests

from utils.safe_fetch import SafeFetcher


@pytest.mark.parametrize(("method", "body"), [
    ("post", {}), ("PATCH", {"json": {"value": 1}}), ("PUT", {"data": iter([b"sample"])}),
])
def test_request_is_not_replayed_after_timeout(monkeypatch, method, body):
    transport = Mock(side_effect=requests.Timeout("response timed out"))
    monkeypatch.setattr(requests.Session, "request", transport)
    fetcher = SafeFetcher(use_robots=False)
    with pytest.raises(requests.Timeout):
        fetcher._request_with_retry(method, "https://example.com", 5, {}, **body)
    transport.assert_called_once()


def test_read_retry_closes_failed_response_and_omits_error_text(monkeypatch, caplog):
    monkeypatch.setattr("utils.safe_fetch.wait_exponential", lambda **kwargs: lambda state: 0)
    failed = Mock(status_code=503)
    failed.raise_for_status.side_effect = requests.HTTPError("sensitive-url-value", response=failed)
    success = Mock(status_code=200)
    transport = Mock(side_effect=[failed, success])
    monkeypatch.setattr(requests.Session, "request", transport)
    fetcher = SafeFetcher(use_robots=False)
    result = fetcher._request_with_retry("GET", "https://example.com", 5, {})
    assert result is success
    failed.close.assert_called_once()
    assert transport.call_count == 2
    assert "sensitive-url-value" not in caplog.text
    result._transport_session.close()


def test_repeated_temporary_failures_allow_recovery(monkeypatch):
    fetcher = SafeFetcher(use_rate_limiting=False, use_robots=False, use_blacklist=False,
                          circuit_breaker_timeout=10)
    now = 100.0
    monkeypatch.setattr("utils.safe_fetch.time.monotonic", lambda: now)
    monkeypatch.setattr("utils.safe_fetch.validate_url_ssrf_safe_pinned", lambda *a, **kw: (True, "", None))
    domain = "example.com"
    url = f"https://{domain}/resource"
    for status in (429, 503, 503):
        response = requests.Response()
        response.status_code = status
        failure = requests.HTTPError(response=response)
        monkeypatch.setattr(fetcher, "_send_request", Mock(side_effect=failure))
        assert fetcher.get(url) is None
        with pytest.raises(ValueError, match="temporarily unavailable"):
            fetcher.get(url)
        now += 10

    good = Mock(status_code=200, headers={})
    good.iter_content.return_value = [b"available"]
    monkeypatch.setattr(fetcher, "_send_request", Mock(return_value=good))
    assert fetcher.get(url) is good
    assert good._content == b"available"
    assert not fetcher._is_domain_blocked(domain)


@pytest.mark.parametrize("status", [403, 404])
def test_page_failure_leaves_domain_available(status):
    fetcher = SafeFetcher(use_robots=False)
    response = requests.Response()
    response.status_code = status
    fetcher._handle_http_error("example.com", requests.HTTPError(response=response))
    assert not fetcher._is_domain_blocked("example.com")


def test_pinned_adapter_preserves_public_response_url(monkeypatch):
    from urllib3.response import HTTPResponse

    from utils.safe_fetch import _PinnedIPAdapter

    def send(adapter, request, **kwargs):
        assert request.url == "https://93.184.216.34/path"
        assert request.headers["Host"] == "example.org"
        return adapter.build_response(request, HTTPResponse(status=200))

    monkeypatch.setattr(requests.adapters.HTTPAdapter, "send", send)
    request = requests.Request("GET", "https://example.org/path").prepare()
    adapter = _PinnedIPAdapter("example.org", "93.184.216.34")
    response = adapter.send(request)
    assert request.url == response.url == response.request.url == "https://example.org/path"


@pytest.mark.asyncio
async def test_async_transport_connects_to_approved_address(monkeypatch):
    import aiohttp

    from utils import async_utils

    monkeypatch.setattr(async_utils, "validate_url_ssrf_safe_pinned", lambda *a, **kw: (True, None, "93.184.216.34"))
    seen = []

    async def connect(connector, request, **kwargs):
        seen.append((request.url.raw_host, request.server_hostname, request.headers["Host"]))
        raise aiohttp.ClientError("test transport")

    monkeypatch.setattr(aiohttp.TCPConnector, "connect", connect)
    fetcher = async_utils.AsyncFetcher(use_safe_fetcher=False)
    await fetcher.fetch_many(["https://example.org/path"])
    assert seen == [("93.184.216.34", "example.org", "example.org")]


def test_explicit_proxy_covers_robots_and_redirects_only_for_this_call(monkeypatch):
    proxy = {"https": "http://proxy.example.test:8080"}
    fetcher = SafeFetcher(use_blacklist=False, use_rate_limiting=False, use_proxy=False)
    calls = []

    def transport(method, url, **kwargs):
        calls.append((url, kwargs.get("proxies")))
        response = requests.Response()
        response.status_code = 200
        response._content = b"User-agent: *\nAllow: /"
        response._content_consumed = True
        if url.endswith("/start"):
            response.status_code = 302
            response.headers["Location"] = "https://next.example.test/end"
        return response

    monkeypatch.setattr("utils.safe_fetch.validate_url_ssrf_safe_pinned", lambda *a, **kw: (True, "", None))
    monkeypatch.setattr("utils.safe_fetch.tor_mode.requests_proxies", lambda: None)
    monkeypatch.setattr(requests.Session, "request", staticmethod(transport))
    assert fetcher.get("https://first.example.test/start", proxies=proxy) is not None
    assert calls == [
        ("https://first.example.test/robots.txt", proxy),
        ("https://first.example.test/start", proxy),
        ("https://next.example.test/robots.txt", proxy),
        ("https://next.example.test/end", proxy),
    ]
    assert fetcher.get("https://first.example.test/plain", allow_redirects=False) is not None
    assert calls[-1] == ("https://first.example.test/plain", None)


@pytest.mark.parametrize(("host", "expected_proxy"), [
    ("[2001:db8::1]", None),
    ("example.org", "http://proxy.example.test:8080"),
])
def test_proxy_choice_reaches_transport(monkeypatch, host, expected_proxy):
    from urllib3.response import HTTPResponse

    monkeypatch.setenv("https_proxy", "http://proxy.example.test:8080")
    monkeypatch.setenv("NO_PROXY", "2001:db8::/32")
    monkeypatch.setenv("no_proxy", "2001:db8::/32")
    monkeypatch.setenv("REQUESTS_CA_BUNDLE", "/example-ca.pem")
    monkeypatch.setattr("utils.safe_fetch.tor_mode.requests_proxies", lambda: {})
    monkeypatch.setattr("utils.safe_fetch.validate_url_ssrf_safe_pinned",
                        lambda *args, **kwargs: (True, "", "2001:db8::1"))

    def send(adapter, request, **kwargs):
        assert requests.utils.select_proxy(request.url, kwargs["proxies"]) == expected_proxy
        assert kwargs["verify"] == "/example-ca.pem"
        return adapter.build_response(request, HTTPResponse(status=200, body=BytesIO(b"ok"), preload_content=False))

    monkeypatch.setattr(requests.adapters.HTTPAdapter, "send", send)
    fetcher = SafeFetcher(use_blacklist=False, use_rate_limiting=False, use_robots=False)
    assert fetcher.get(f"https://{host}/") is not None
