"""
Security Test Suite: HTTP Redirect Validation

Tests for SSRF protection via HTTP redirect validation.
Prevents attacks where legitimate URLs redirect to internal services.

OWASP Top 10 2021: A10 - Server-Side Request Forgery (SSRF)
Attack Vector: Open Redirect -> Internal Service Access

Test Categories:
1. Safe Redirects (should be allowed)
2. Malicious Redirects (should be blocked)
3. Redirect Chain Validation
4. HTTP Status Code Handling
5. Relative vs Absolute Redirects
"""
import logging
import socket
from unittest.mock import Mock, patch

import pytest
import requests

from utils.safe_fetch import SafeFetcher


def test_redirect_body_is_not_read_before_safe_fetch_handles_it(monkeypatch):
    from utils.safe_fetch import _ManualRedirectSession

    response = requests.Response()
    response.status_code = 302
    response.headers["Location"] = "/another-page"
    response.raw = Mock(_original_response=None)
    adapter = Mock()
    adapter.send.return_value = response
    monkeypatch.setattr(_ManualRedirectSession, "get_adapter", lambda self, url: adapter)

    with _ManualRedirectSession() as session:
        assert session.get("https://example.com/page", stream=True, allow_redirects=False) is response
    response.raw.stream.assert_not_called()
    response.raw.read.assert_not_called()


def test_redirect_policy_blocks_target_before_dns_and_releases_response(monkeypatch):
    fetcher = SafeFetcher(use_proxy=False, use_robots=False)
    redirected = Mock(status_code=302, headers={"Location": "https://outside.example/alice"})
    transport = Mock(return_value=redirected)
    validate_target = Mock()
    monkeypatch.setattr(fetcher, "_request_with_retry", transport)
    monkeypatch.setattr(fetcher, "_assert_redirect_safe", validate_target)
    policy = Mock(return_value=False)

    with pytest.raises(ValueError, match="outside the permitted routes"):
        fetcher._validate_and_follow_redirects("https://profile.example/alice", "GET", 5, {}, redirect_allowed=policy)

    redirected.close.assert_called_once()
    policy.assert_called_once_with("https://outside.example/alice")
    validate_target.assert_not_called()
    transport.assert_called_once()


@pytest.mark.parametrize(("method", "status"), [("HEAD", 200), ("GET", 304)])
def test_bodyless_responses_keep_advertised_representation_size(monkeypatch, method, status):
    fetcher = SafeFetcher(use_proxy=False, use_robots=False)
    monkeypatch.setattr(fetcher, "_enforce_pre_fetch_policies", lambda url: ("example.com", None))
    response = Mock(status_code=status, headers={"Content-Length": "10485760"})
    monkeypatch.setattr(fetcher, "_send_request", Mock(return_value=response))

    assert fetcher.fetch("https://example.com/", method=method, max_size_mb=1) is response
    assert response.headers["Content-Length"] == "10485760"
    assert response._content == b""
    response.iter_content.assert_not_called()
    response.close.assert_called_once()


def test_every_redirect_and_retry_consumes_a_crawl_slot(monkeypatch):
    from utils import safe_fetch

    fetcher = SafeFetcher(use_proxy=False, use_robots=False)
    start = "https://first.example/page"
    target = "https://second.example/page"
    monkeypatch.setattr(safe_fetch, "validate_url_ssrf_safe_pinned", lambda *args, **kwargs: (True, None, "8.8.8.8"))
    monkeypatch.setattr(safe_fetch, "wait_exponential", lambda **kwargs: lambda retry_state: 0)
    slots = Mock()
    monkeypatch.setattr(fetcher.throttler, "wait_if_needed", slots)
    request = Mock(side_effect=[
        requests.Timeout(),
        Mock(status_code=302, headers={"Location": target}),
        Mock(status_code=200, headers={}, iter_content=Mock(return_value=[b"ok"])),
    ])
    monkeypatch.setattr(requests.Session, "request", request)

    assert fetcher.get(start)._content == b"ok"
    assert [call.args[0] for call in slots.call_args_list] == [start, start, target]


@pytest.mark.parametrize(("status", "allowed"), [(404, True), (410, True), (401, False), (429, False), (206, False)])
def test_robots_refusals_do_not_grant_crawl_permission(status, allowed):
    from utils.rate_limiter import RobotsChecker

    response = Mock(status_code=status)
    checker = RobotsChecker(fetch=Mock(return_value=response))
    assert checker.can_fetch("https://example.com/profile") is allowed


def test_robots_lookup_omits_page_credentials_and_reuses_site_rules(caplog):
    from utils.rate_limiter import RobotsChecker

    fetch = Mock(return_value=Mock(status_code=404))
    checker = RobotsChecker(fetch=fetch)
    with caplog.at_level(logging.INFO):
        assert checker.can_fetch("https://account:sample-secret@example.com:8443/page")
        assert checker.can_fetch("https://example.com:8443/other")

    fetch.assert_called_once_with("https://example.com:8443/robots.txt")
    assert "sample-secret" not in caplog.text


def test_robots_redirect_uses_the_crawlers_network_policy(monkeypatch):
    from utils import safe_fetch

    url = "https://example.com/robots.txt"
    redirected_url = "https://example.net/robots.txt"
    validate = Mock(side_effect=[(True, None, "8.8.8.8"), (False, "Outside allowlist", None)])
    monkeypatch.setattr(safe_fetch, "validate_url_ssrf_safe_pinned", validate)
    transport = Mock(return_value=Mock(status_code=302, headers={"Location": redirected_url}))
    monkeypatch.setattr(SafeFetcher, "_request_with_retry", transport)

    fetcher = SafeFetcher(allowed_domains={"example.com"}, use_proxy=False)
    assert fetcher.throttler.can_fetch("https://example.com/page") is False
    transport.assert_called_once()
    assert transport.call_args.kwargs["allow_redirects"] is False
    assert transport.call_args.kwargs["pinned_ip"] == "8.8.8.8"
    assert [call.args[0] for call in validate.call_args_list] == [url, redirected_url]
    assert validate.call_args.kwargs["allowed_domains"] == ["example.com"]


def test_crawler_caches_evict_old_domains_and_release_idle_robots_locks(monkeypatch):
    from utils import rate_limiter, safe_fetch

    monkeypatch.setattr(rate_limiter, "_MAX_ROBOTS_CACHE_ENTRIES", 2)
    monkeypatch.setattr(safe_fetch, "_MAX_FAILURE_DOMAINS", 2)
    now = Mock(return_value=100.0)
    monkeypatch.setattr(safe_fetch.time, "monotonic", now)
    response = Mock(status_code=200, text="User-agent: *\nDisallow: /private\n")
    robots = rate_limiter.RobotsChecker(fetch=Mock(return_value=response))
    fetcher = SafeFetcher(use_proxy=False, use_robots=False)

    for domain in ("first.example", "second.example", "third.example"):
        assert not robots.can_fetch(f"https://{domain}/private")
        fetcher._record_failure(domain, is_permanent=True)

    assert list(robots.parsers) == ["https://second.example/robots.txt", "https://third.example/robots.txt"]
    assert set(robots.last_fetch) == set(robots.parsers)
    assert not robots._fetch_locks
    assert not fetcher._is_domain_blocked("first.example")
    assert fetcher._is_domain_blocked("third.example")
    now.return_value += safe_fetch._DNS_FAILURE_COOLDOWN
    assert not fetcher._is_domain_blocked("third.example")


def test_crawler_domain_limits_preserve_live_reservations(monkeypatch):
    from utils import rate_limiter

    now = Mock(return_value=100.0)
    sleep = Mock()
    monkeypatch.setattr(rate_limiter, "_MAX_TRACKED_CRAWL_DOMAINS", 1)
    monkeypatch.setattr(rate_limiter.time, "monotonic", now)
    monkeypatch.setattr(rate_limiter.time, "sleep", sleep)
    limiter = rate_limiter.RateLimiter()
    host = limiter.get_domain("https://Example.com./")
    assert host == limiter.get_domain("https://example.com:8443/") == "example.com"
    limiter.wait(host)
    with pytest.raises(ValueError, match="active crawler domains"):
        limiter.wait("other.example")
    limiter.wait(host)
    sleep.assert_called_once_with(1.0)

    now.return_value = 132.0
    limiter.wait("other.example")
    assert list(limiter.last_request_time) == ["other.example"]


def test_redirect_drops_credentials_on_origin_change(monkeypatch):
    fetcher = SafeFetcher(use_robots=False)
    monkeypatch.setattr(fetcher, "_assert_redirect_safe", Mock(return_value="8.8.8.8"))
    transport = Mock(side_effect=[
        Mock(status_code=302, headers={"Location": "https://example.com:8443/next"}),
        Mock(status_code=200),
    ])
    monkeypatch.setattr(fetcher, "_request_with_retry", transport)

    fetcher._validate_and_follow_redirects(
        "https://example.com/page", "GET", 5,
        {"Authorization": "test-auth", "X-API-Key": "test-key", "X-Service-Token": "custom", "Accept": "text/html"},
        auth=("user", "test-password"), cookies={"session": "test-session"},
        cert="test-cert.pem", params={"token": "test-token"},
    )
    forwarded = transport.call_args.kwargs
    assert forwarded["headers"] == {"Accept": "text/html"}
    assert "auth" not in forwarded
    assert "cert" not in forwarded
    assert "cookies" not in forwarded
    assert "params" not in forwarded


class TestSafeRedirects:
    """Test that legitimate redirects are allowed."""
    
    @patch('utils.validators.socket.getaddrinfo')
    @patch('requests.Session.request')
    def test_allow_redirect_to_public_domain(self, mock_request, mock_getaddrinfo):
        """Allow redirect from public domain to another public domain"""
        # Mock DNS resolution for both URLs (all public IPs)
        mock_getaddrinfo.return_value = [
            (socket.AF_INET, socket.SOCK_STREAM, 0, '', ('93.184.216.34', 80))
        ]
        
        # First request: 301 redirect
        redirect_response = Mock()
        redirect_response.status_code = 301
        redirect_response.headers = {'Location': 'https://example.com/target'}
        redirect_response.raise_for_status = Mock()
        
        # Second request: final content
        final_response = Mock()
        final_response.status_code = 200
        final_response.headers = {}
        final_response.text = "Content"
        final_response.raise_for_status = Mock()
        final_response.iter_content = Mock(return_value=[b"Content"])
        
        mock_request.side_effect = [redirect_response, final_response]
        
        fetcher = SafeFetcher(
            use_rate_limiting=False,
            use_blacklist=False,
            use_robots=False
        )
        
        response = fetcher.fetch("https://start.com/redirect")
        assert response is not None
        assert response.status_code == 200
    
    @patch('utils.validators.socket.getaddrinfo')
    @patch('requests.Session.request')
    def test_allow_redirect_chain(self, mock_request, mock_getaddrinfo):
        """Allow chain of redirects between public domains"""
        mock_getaddrinfo.return_value = [
            (socket.AF_INET, socket.SOCK_STREAM, 0, '', ('8.8.8.8', 80))
        ]
        
        # Chain: URL1 -> URL2 -> URL3 -> Final
        r1 = Mock(status_code=301, headers={'Location': 'https://url2.com'}, raise_for_status=Mock())
        r2 = Mock(status_code=302, headers={'Location': 'https://url3.com'}, raise_for_status=Mock())
        r3 = Mock(status_code=307, headers={'Location': 'https://final.com'}, raise_for_status=Mock())
        r4 = Mock(status_code=200, headers={}, text="Final content", raise_for_status=Mock(), iter_content=Mock(return_value=[b"Final content"]))
        
        mock_request.side_effect = [r1, r2, r3, r4]
        
        fetcher = SafeFetcher(
            use_rate_limiting=False,
            use_blacklist=False,
            use_robots=False
        )
        
        response = fetcher.fetch("https://url1.com/start")
        assert response is not None
        assert response.status_code == 200
    
    @patch('utils.validators.socket.getaddrinfo')
    @patch('requests.Session.request')
    def test_allow_relative_redirect(self, mock_request, mock_getaddrinfo):
        """Allow relative redirects on same domain"""
        mock_getaddrinfo.return_value = [
            (socket.AF_INET, socket.SOCK_STREAM, 0, '', ('93.184.216.34', 80))
        ]
        
        # Relative redirect: /page1 -> /page2
        r1 = Mock(status_code=302, headers={'Location': '/page2'}, raise_for_status=Mock())
        r2 = Mock(status_code=200, headers={}, text="Content", raise_for_status=Mock(), iter_content=Mock(return_value=[b"Content"]))
        
        mock_request.side_effect = [r1, r2]
        
        fetcher = SafeFetcher(
            use_rate_limiting=False,
            use_blacklist=False,
            use_robots=False
        )
        
        response = fetcher.fetch("https://example.com/page1")
        assert response is not None
        assert response.status_code == 200


class TestMaliciousRedirects:
    """Test that malicious redirects are blocked."""
    
    @patch('utils.validators.socket.getaddrinfo')
    @patch('requests.Session.request')
    def test_block_redirect_to_localhost(self, mock_request, mock_getaddrinfo):
        """Block redirect from public domain to localhost"""
        # First DNS lookup: public IP (safe)
        # Second DNS lookup: loopback IP (dangerous)
        mock_getaddrinfo.side_effect = [
            [(socket.AF_INET, socket.SOCK_STREAM, 0, '', ('93.184.216.34', 80))],  # Initial URL
            [(socket.AF_INET, socket.SOCK_STREAM, 0, '', ('93.184.216.34', 80))],  # DNS rebinding check
            [(socket.AF_INET, socket.SOCK_STREAM, 0, '', ('127.0.0.1', 80))],      # Redirect target
        ]
        
        # Redirect to localhost
        redirect_response = Mock()
        redirect_response.status_code = 302
        redirect_response.headers = {'Location': 'http://localhost/admin'}
        
        mock_request.return_value = redirect_response
        
        fetcher = SafeFetcher(
            use_rate_limiting=False,
            use_blacklist=False,
            use_robots=False
        )
        
        with pytest.raises(ValueError) as exc_info:
            fetcher.fetch("https://trusted.com/redirect")
        
        assert "ssrf" in str(exc_info.value).lower()
        assert "redirect" in str(exc_info.value).lower()
    
    @patch('utils.validators.socket.getaddrinfo')
    @patch('requests.Session.request')
    def test_block_redirect_to_private_ip(self, mock_request, mock_getaddrinfo):
        """Block redirect to private IP range"""
        mock_getaddrinfo.side_effect = [
            [(socket.AF_INET, socket.SOCK_STREAM, 0, '', ('8.8.8.8', 80))],         # Initial URL
            [(socket.AF_INET, socket.SOCK_STREAM, 0, '', ('8.8.8.8', 80))],         # DNS rebinding check
            [(socket.AF_INET, socket.SOCK_STREAM, 0, '', ('192.168.1.1', 80))],     # Redirect target
        ]
        
        redirect_response = Mock()
        redirect_response.status_code = 301
        redirect_response.headers = {'Location': 'http://192.168.1.1/internal'}
        
        mock_request.return_value = redirect_response
        
        fetcher = SafeFetcher(
            use_rate_limiting=False,
            use_blacklist=False,
            use_robots=False
        )
        
        with pytest.raises(ValueError) as exc_info:
            fetcher.fetch("https://public.com/evil-redirect")
        
        assert "ssrf" in str(exc_info.value).lower()
        assert "private" in str(exc_info.value).lower()
    
    @patch('utils.validators.socket.getaddrinfo')
    @patch('requests.Session.request')
    def test_block_redirect_to_aws_metadata(self, mock_request, mock_getaddrinfo):
        """Block redirect to AWS metadata service"""
        mock_getaddrinfo.side_effect = [
            [(socket.AF_INET, socket.SOCK_STREAM, 0, '', ('1.2.3.4', 80))],         # Initial URL
            [(socket.AF_INET, socket.SOCK_STREAM, 0, '', ('1.2.3.4', 80))],         # DNS rebinding check
            [(socket.AF_INET, socket.SOCK_STREAM, 0, '', ('169.254.169.254', 80))], # AWS metadata
        ]
        
        redirect_response = Mock()
        redirect_response.status_code = 302
        redirect_response.headers = {'Location': 'http://169.254.169.254/latest/meta-data/'}
        
        mock_request.return_value = redirect_response
        
        fetcher = SafeFetcher(
            use_rate_limiting=False,
            use_blacklist=False,
            use_robots=False
        )
        
        with pytest.raises(ValueError) as exc_info:
            fetcher.fetch("https://attacker.com/redirect-to-aws")
        
        assert "ssrf" in str(exc_info.value).lower()
    
    @patch('utils.validators.socket.getaddrinfo')
    @patch('requests.Session.request')
    def test_block_redirect_chain_with_one_bad_hop(self, mock_request, mock_getaddrinfo):
        """Block redirect chain if any hop is malicious"""
        mock_getaddrinfo.side_effect = [
            # Initial URL (safe)
            [(socket.AF_INET, socket.SOCK_STREAM, 0, '', ('8.8.8.8', 80))],
            [(socket.AF_INET, socket.SOCK_STREAM, 0, '', ('8.8.8.8', 80))],
            # First redirect (safe)
            [(socket.AF_INET, socket.SOCK_STREAM, 0, '', ('1.1.1.1', 80))],
            [(socket.AF_INET, socket.SOCK_STREAM, 0, '', ('1.1.1.1', 80))],
            # Second redirect (DANGEROUS - localhost)
            [(socket.AF_INET, socket.SOCK_STREAM, 0, '', ('127.0.0.1', 80))],
        ]
        
        r1 = Mock(status_code=301, headers={'Location': 'https://step2.com'}, raise_for_status=Mock())
        r2 = Mock(status_code=302, headers={'Location': 'http://127.0.0.1/admin'}, raise_for_status=Mock())
        
        mock_request.side_effect = [r1, r2]
        
        fetcher = SafeFetcher(
            use_rate_limiting=False,
            use_blacklist=False,
            use_robots=False
        )
        
        with pytest.raises(ValueError) as exc_info:
            fetcher.fetch("https://start.com")
        
        assert "ssrf" in str(exc_info.value).lower()


class TestRedirectChainLimits:
    """Test redirect chain depth limits."""
    
    @patch('utils.validators.socket.getaddrinfo')
    @patch('requests.Session.request')
    def test_block_infinite_redirect_loop(self, mock_request, mock_getaddrinfo):
        """Block infinite redirect loops"""
        mock_getaddrinfo.return_value = [
            (socket.AF_INET, socket.SOCK_STREAM, 0, '', ('8.8.8.8', 80))
        ]
        
        # Infinite loop: URL1 -> URL2 -> URL1 -> URL2 ...
        r1 = Mock(status_code=301, headers={'Location': 'https://url2.com'}, raise_for_status=Mock())
        r2 = Mock(status_code=301, headers={'Location': 'https://url1.com'}, raise_for_status=Mock())
        
        mock_request.side_effect = [r1, r2, r1, r2, r1, r2, r1, r2]  # More than max
        
        fetcher = SafeFetcher(
            use_rate_limiting=False,
            use_blacklist=False,
            use_robots=False
        )
        
        with pytest.raises(requests.TooManyRedirects):
            fetcher.fetch("https://url1.com")
    
    @patch('utils.validators.socket.getaddrinfo')
    @patch('requests.Session.request')
    def test_block_excessive_redirect_chain(self, mock_request, mock_getaddrinfo):
        """Block redirect chains exceeding max depth"""
        mock_getaddrinfo.return_value = [
            (socket.AF_INET, socket.SOCK_STREAM, 0, '', ('8.8.8.8', 80))
        ]
        
        # 10 redirects (exceeds default max of 5)
        responses = [
            Mock(status_code=301, headers={'Location': f'https://step{i}.com'})
            for i in range(10)
        ]
        
        mock_request.side_effect = responses
        
        fetcher = SafeFetcher(
            use_rate_limiting=False,
            use_blacklist=False,
            use_robots=False
        )
        
        with pytest.raises(requests.TooManyRedirects):
            fetcher.fetch("https://start.com")


class TestHTTPStatusCodes:
    """Test different HTTP redirect status codes."""
    
    @patch('utils.validators.socket.getaddrinfo')
    @patch('requests.Session.request')
    def test_handle_301_moved_permanently(self, mock_request, mock_getaddrinfo):
        """Handle 301 Moved Permanently"""
        mock_getaddrinfo.return_value = [
            (socket.AF_INET, socket.SOCK_STREAM, 0, '', ('8.8.8.8', 80))
        ]
        
        r1 = Mock(status_code=301, headers={'Location': 'https://new.com'}, raise_for_status=Mock())
        r2 = Mock(status_code=200, headers={}, text="Content", raise_for_status=Mock(), iter_content=Mock(return_value=[b"Content"]))
        
        mock_request.side_effect = [r1, r2]
        
        fetcher = SafeFetcher(
            use_rate_limiting=False,
            use_blacklist=False,
            use_robots=False
        )
        
        response = fetcher.fetch("https://old.com")
        assert response is not None
        assert response.status_code == 200
    
    @patch('utils.validators.socket.getaddrinfo')
    @patch('requests.Session.request')
    def test_handle_302_found(self, mock_request, mock_getaddrinfo):
        """Handle 302 Found"""
        mock_getaddrinfo.return_value = [
            (socket.AF_INET, socket.SOCK_STREAM, 0, '', ('8.8.8.8', 80))
        ]
        
        r1 = Mock(status_code=302, headers={'Location': 'https://temp.com'}, raise_for_status=Mock())
        r2 = Mock(status_code=200, headers={}, text="Content", raise_for_status=Mock(), iter_content=Mock(return_value=[b"Content"]))
        
        mock_request.side_effect = [r1, r2]
        
        fetcher = SafeFetcher(
            use_rate_limiting=False,
            use_blacklist=False,
            use_robots=False
        )
        
        response = fetcher.fetch("https://site.com")
        assert response is not None
        assert response.status_code == 200
    
    @patch('utils.validators.socket.getaddrinfo')
    @patch('requests.Session.request')
    def test_handle_303_see_other_changes_to_get(self, mock_request, mock_getaddrinfo):
        """303 See Other should change POST to GET"""
        mock_getaddrinfo.return_value = [
            (socket.AF_INET, socket.SOCK_STREAM, 0, '', ('8.8.8.8', 80))
        ]
        
        r1 = Mock(status_code=303, headers={'Location': 'https://result.com'}, raise_for_status=Mock())
        r2 = Mock(status_code=200, headers={}, text="Result", raise_for_status=Mock(), iter_content=Mock(return_value=[b"Result"]))
        
        mock_request.side_effect = [r1, r2]
        
        fetcher = SafeFetcher(
            use_rate_limiting=False,
            use_blacklist=False,
            use_robots=False
        )
        
        # POST request with 303 should convert to GET
        response = fetcher.fetch("https://form.com", method="POST", data={'key': 'value'})
        assert response is not None
        assert response.status_code == 200
    
    @patch('utils.validators.socket.getaddrinfo')
    @patch('requests.Session.request')
    def test_handle_307_temporary_redirect(self, mock_request, mock_getaddrinfo):
        """Handle 307 Temporary Redirect (preserves method)"""
        mock_getaddrinfo.return_value = [
            (socket.AF_INET, socket.SOCK_STREAM, 0, '', ('8.8.8.8', 80))
        ]
        
        r1 = Mock(status_code=307, headers={'Location': 'https://temp.com'}, raise_for_status=Mock())
        r2 = Mock(status_code=200, headers={}, text="Content", raise_for_status=Mock(), iter_content=Mock(return_value=[b"Content"]))
        
        mock_request.side_effect = [r1, r2]
        
        fetcher = SafeFetcher(
            use_rate_limiting=False,
            use_blacklist=False,
            use_robots=False
        )
        
        response = fetcher.fetch("https://site.com")
        assert response is not None
        assert response.status_code == 200
    
    @patch('utils.validators.socket.getaddrinfo')
    @patch('requests.Session.request')
    def test_handle_308_permanent_redirect(self, mock_request, mock_getaddrinfo):
        """Handle 308 Permanent Redirect"""
        mock_getaddrinfo.return_value = [
            (socket.AF_INET, socket.SOCK_STREAM, 0, '', ('8.8.8.8', 80))
        ]
        
        r1 = Mock(status_code=308, headers={'Location': 'https://new.com'}, raise_for_status=Mock())
        r2 = Mock(status_code=200, headers={}, text="Content", raise_for_status=Mock(), iter_content=Mock(return_value=[b"Content"]))
        
        mock_request.side_effect = [r1, r2]
        
        fetcher = SafeFetcher(
            use_rate_limiting=False,
            use_blacklist=False,
            use_robots=False
        )
        
        response = fetcher.fetch("https://old.com")
        assert response is not None
        assert response.status_code == 200


class TestEdgeCases:
    """Test edge cases and error handling."""
    
    @patch('utils.validators.socket.getaddrinfo')
    @patch('requests.Session.request')
    def test_redirect_without_location_header(self, mock_request, mock_getaddrinfo):
        """Handle redirect without Location header"""
        mock_getaddrinfo.return_value = [
            (socket.AF_INET, socket.SOCK_STREAM, 0, '', ('8.8.8.8', 80))
        ]
        
        # Redirect without Location header (malformed) - should be returned as-is
        # Since there's no Location header, no redirect happens, so we need iter_content
        r1 = Mock(
            status_code=302, 
            headers={}, 
            raise_for_status=Mock(),
            iter_content=Mock(return_value=[b""])
        )
        
        mock_request.return_value = r1
        
        fetcher = SafeFetcher(
            use_rate_limiting=False,
            use_blacklist=False,
            use_robots=False
        )
        
        # Should return the redirect response as-is (no Location means no redirect)
        response = fetcher.fetch("https://broken.com")
        assert response is not None
        assert response.status_code == 302
    
    @patch('utils.validators.socket.getaddrinfo')
    @patch('requests.Session.request')
    def test_non_redirect_status_codes_not_followed(self, mock_request, mock_getaddrinfo):
        """Non-redirect status codes should not be treated as redirects"""
        mock_getaddrinfo.return_value = [
            (socket.AF_INET, socket.SOCK_STREAM, 0, '', ('8.8.8.8', 80))
        ]
        
        # 200 OK with Location header (not a redirect)
        r1 = Mock(status_code=200, headers={'Location': 'https://other.com'}, text="Content", raise_for_status=Mock(), iter_content=Mock(return_value=[b"Content"]))
        
        mock_request.return_value = r1
        
        fetcher = SafeFetcher(
            use_rate_limiting=False,
            use_blacklist=False,
            use_robots=False
        )
        
        response = fetcher.fetch("https://site.com")
        assert response is not None
        assert response.status_code == 200
        # Should NOT follow the Location header


if __name__ == "__main__":
    pytest.main([__file__, "-v", "--tb=short"])


@pytest.mark.parametrize("status", [301, 302, 303])
def test_redirect_to_get_discards_upload_and_payload_headers(monkeypatch, status):
    fetcher = SafeFetcher(use_robots=False)
    monkeypatch.setattr(fetcher, "_assert_redirect_safe", lambda url: None)
    transport = Mock(side_effect=[
        Mock(status_code=status, headers={"Location": "/result"}), Mock(status_code=200),
    ])
    monkeypatch.setattr(fetcher, "_request_with_retry", transport)
    fetcher._validate_and_follow_redirects(
        "https://example.com/upload", "post", 5,
        {"Content-Type": "multipart/form-data", "Content-Length": "10", "Accept": "text/plain"},
        files={"document": ("test.txt", b"sample")},
    )
    forwarded = transport.call_args.kwargs
    assert forwarded["method"] == "GET"
    assert "files" not in forwarded
    assert forwarded["headers"] == {"Accept": "text/plain"}


@pytest.mark.parametrize("status", [307, 308])
def test_redirect_preserves_body_only_on_same_origin(monkeypatch, status):
    fetcher = SafeFetcher(use_robots=False)
    monkeypatch.setattr(fetcher, "_assert_redirect_safe", lambda url: None)
    transport = Mock(side_effect=[
        Mock(status_code=status, headers={"Location": "/next"}),
        Mock(status_code=status, headers={"Location": "https://other.example/next"}),
    ])
    monkeypatch.setattr(fetcher, "_request_with_retry", transport)
    with pytest.raises(ValueError, match="different origin"):
        fetcher._validate_and_follow_redirects(
            "https://example.com/form", "POST", 5, {}, json={"field": "sample"},
        )
    assert transport.call_count == 2
    assert transport.call_args.kwargs["json"] == {"field": "sample"}


@pytest.mark.parametrize("status, method, expected", [
    (303, "POST", "GET"), (303, "HEAD", "HEAD"), (301, "POST", "GET"), (302, "PUT", "PUT"), (307, "POST", "POST"),
])
def test_redirected_request_keeps_the_body_only_with_its_method(status, method, expected):
    kwargs = {"data": b"payload", "auth": ("user", "secret"), "timeout_hint": 1}
    headers = {"Content-Type": "text/plain", "Accept": "text/plain", "X-Api-Key": "secret"}
    next_method, next_headers = SafeFetcher._redirected_request(status, method, headers, kwargs, cross_origin=False)
    assert next_method == expected
    assert ("data" in kwargs) == (expected == method)
    assert ("Content-Type" in next_headers) == (expected == method)
    assert next_headers["X-Api-Key"] == "secret" and kwargs["auth"] == ("user", "secret")


def test_redirected_request_strips_credentials_for_another_origin():
    kwargs = {"auth": ("user", "secret"), "cert": "client.pem", "cookies": {"sid": "1"}, "verify": True}
    headers = {"Authorization": "Bearer secret", "X-Api-Key": "secret", "Accept": "text/html", "User-Agent": "test"}
    method, forwarded = SafeFetcher._redirected_request(302, "GET", headers, kwargs, cross_origin=True)
    assert (method, forwarded, kwargs) == ("GET", {"Accept": "text/html", "User-Agent": "test"}, {"verify": True})
    assert "Authorization" in headers  # the caller's mapping is not modified
