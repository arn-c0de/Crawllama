"""Tests for Tor mode (utils.tor_mode): config, activation, verification, leak guards."""
import asyncio
import os
import socket
from concurrent.futures import ThreadPoolExecutor
from threading import Event
from unittest.mock import MagicMock, patch

import pytest
import requests

from utils import tor_mode
from utils.tor_mode import (
    TorConfig,
    TorConfigurationError,
    TorUnavailableError,
    load_tor_config,
)

TOR_ENV_VARS = (
    tor_mode.ENV_TOR_MODE,
    tor_mode.ENV_SOCKS_HOST,
    tor_mode.ENV_SOCKS_PORT,
)


@pytest.fixture(autouse=True)
def _clean_tor_state():
    """Run each test with Tor mode off and a clean proxy environment."""
    saved = {var: os.environ.get(var) for var in (*TOR_ENV_VARS, *tor_mode._MANAGED_ENV_VARS)}
    for var in saved:
        os.environ.pop(var, None)
    yield
    if tor_mode.is_tor_enabled():
        tor_mode.deactivate()
    for var, value in saved.items():
        if value is None:
            os.environ.pop(var, None)
        else:
            os.environ[var] = value


def _activate(host: str = "127.0.0.1", port: int = 9050) -> TorConfig:
    config = TorConfig(enabled=True, socks_host=host, socks_port=port)
    tor_mode.activate(config)
    return config


class TestLoadTorConfig:
    def test_disabled_by_default(self):
        config = load_tor_config({})
        assert config.enabled is False
        assert config.socks_host == "127.0.0.1"
        assert config.socks_port == 9050

    def test_enabled_via_env_var(self):
        os.environ[tor_mode.ENV_TOR_MODE] = "1"
        assert load_tor_config({}).enabled is True

    def test_enabled_via_config_section(self):
        config = load_tor_config({"tor": {"enabled": True}})
        assert config.enabled is True

    def test_env_var_overrides_config_section(self):
        os.environ[tor_mode.ENV_TOR_MODE] = "0"
        config = load_tor_config({"tor": {"enabled": True}})
        assert config.enabled is False

    def test_empty_env_var_falls_back_to_config(self):
        os.environ[tor_mode.ENV_TOR_MODE] = ""
        config = load_tor_config({"tor": {"enabled": True}})
        assert config.enabled is True

    def test_custom_host_and_port(self):
        config = load_tor_config({"tor": {"socks_host": "10.0.0.5", "socks_port": 9150}})
        assert config.socks_host == "10.0.0.5"
        assert config.socks_port == 9150

    def test_env_host_port_override_config(self):
        os.environ[tor_mode.ENV_SOCKS_HOST] = "192.168.1.2"
        os.environ[tor_mode.ENV_SOCKS_PORT] = "9999"
        config = load_tor_config({"tor": {"socks_host": "10.0.0.5", "socks_port": 9150}})
        assert config.socks_host == "192.168.1.2"
        assert config.socks_port == 9999

    @pytest.mark.parametrize("bad_port", ["abc", "0", "70000", "-1"])
    def test_invalid_port_raises(self, bad_port):
        os.environ[tor_mode.ENV_SOCKS_PORT] = bad_port
        with pytest.raises(TorConfigurationError):
            load_tor_config({})

    def test_proxy_url_uses_remote_dns_scheme(self):
        config = TorConfig(enabled=True, socks_host="127.0.0.1", socks_port=9050)
        assert config.proxy_url == "socks5h://127.0.0.1:9050"


class TestActivation:
    def test_activate_sets_state_and_environment(self):
        config = _activate()

        assert tor_mode.is_tor_enabled() is True
        assert tor_mode.get_tor_config() == config
        assert tor_mode.proxy_url() == "socks5h://127.0.0.1:9050"
        for var in ("HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY", "DDGS_PROXY"):
            assert os.environ[var] == "socks5h://127.0.0.1:9050"
        assert os.environ["NO_PROXY"] == os.environ["no_proxy"] == ""

    def test_no_proxy_exceptions_are_restored_only_after_deactivation(self):
        os.environ["NO_PROXY"] = "internal.example"
        os.environ["no_proxy"] = "other.example"
        _activate()
        assert os.environ["NO_PROXY"] == os.environ["no_proxy"] == ""
        tor_mode.deactivate()
        assert os.environ["NO_PROXY"] == "internal.example"
        assert os.environ["no_proxy"] == "other.example"

    @pytest.mark.parametrize("host", ["::1", "[::1]"])
    def test_tor_proxy_formats_ipv6_hosts(self, host):
        assert TorConfig(enabled=True, socks_host=host).proxy_url == "socks5h://[::1]:9050"

    def test_invalid_proxy_host_does_not_change_environment(self, monkeypatch):
        monkeypatch.setenv("HTTPS_PROXY", "http://proxy.example:8080")
        with pytest.raises(TorConfigurationError, match="Invalid Tor SOCKS host"):
            tor_mode.activate(TorConfig(enabled=True, socks_host="name:fixture@proxy.example"))
        assert not tor_mode.is_tor_enabled()
        assert os.environ["HTTPS_PROXY"] == "http://proxy.example:8080"

    def test_activate_rejects_disabled_config(self):
        with pytest.raises(TorConfigurationError):
            tor_mode.activate(TorConfig(enabled=False))

    def test_deactivate_restores_environment(self):
        os.environ["HTTPS_PROXY"] = "http://corp-proxy:8080"
        _activate()
        tor_mode.deactivate()

        assert tor_mode.is_tor_enabled() is False
        assert os.environ["HTTPS_PROXY"] == "http://corp-proxy:8080"
        assert "HTTP_PROXY" not in os.environ

    def test_helpers_inactive_when_off(self):
        assert tor_mode.is_tor_enabled() is False
        assert tor_mode.proxy_url() is None
        assert tor_mode.requests_proxies() == {}
        assert tor_mode.ddgs_proxy() is None
        assert tor_mode.aiohttp_connector() is None
        assert tor_mode.sdk_http_client() is None

    def test_requests_proxies_when_active(self):
        _activate(port=9150)
        assert tor_mode.requests_proxies() == {
            "http": "socks5h://127.0.0.1:9150",
            "https": "socks5h://127.0.0.1:9150",
        }


class TestLocalBypass:
    @pytest.mark.parametrize("host", ["localhost", "127.0.0.1", "::1", "192.168.178.100", "10.1.2.3"])
    def test_local_hosts_bypass(self, host):
        assert tor_mode.is_local_bypass_host(host) is True

    @pytest.mark.parametrize("host", ["example.com", "8.8.8.8", "1.1.1.1"])
    def test_public_hosts_do_not_bypass(self, host):
        assert tor_mode.is_local_bypass_host(host) is False


def test_tor_routing_ignores_no_proxy_for_provider_requests(monkeypatch):
    from core.ollama_http import OllamaSession
    from utils.http_response import NoRedirectSession

    _activate()
    monkeypatch.setenv("no_proxy", ".wikipedia.org")
    with NoRedirectSession() as provider, OllamaSession() as ollama:
        local = "http://127.0.0.1:11434"
        remote = "https://en.wikipedia.org"
        for session in (provider, ollama):
            settings = session.merge_environment_settings(remote, {}, None, None, None)
            assert settings["proxies"] == tor_mode.requests_proxies()
        assert provider.merge_environment_settings(local, {}, None, None, None)["proxies"]
        assert not ollama.merge_environment_settings(local, {}, None, None, None)["proxies"]


def test_regular_proxy_crawling_does_not_resolve_initial_or_redirect_hosts(monkeypatch):
    from utils.safe_fetch import SafeFetcher

    monkeypatch.setenv("HTTPS_PROXY", "socks5h://127.0.0.1:9050")
    fetcher = SafeFetcher(use_robots=False)
    with patch("socket.getaddrinfo") as resolve:
        with pytest.raises(ValueError, match="requires verified Tor"):
            fetcher.get("https://example.com/")
        with pytest.raises(ValueError, match="requires verified Tor"):
            fetcher._assert_redirect_safe("https://example.org/")
        assert fetcher._validate_destination("https://8.8.8.8/") == (True, None, "8.8.8.8")
        assert not fetcher._validate_destination("https://127.0.0.1/")[0]
        resolve.assert_not_called()


def test_regular_proxy_uses_remote_dns_for_fixed_providers_and_keeps_ollama_local(monkeypatch):
    from core.ollama_http import OllamaSession
    from utils.http_response import NoRedirectSession

    monkeypatch.setenv("HTTP_PROXY", "socks5://127.0.0.1:9050")
    with NoRedirectSession() as provider, OllamaSession() as ollama:
        settings = provider.merge_environment_settings("https://example.com", {}, None, None, None)
        assert settings["proxies"]["https"] == "socks5h://127.0.0.1:9050"
        assert not ollama.merge_environment_settings("http://127.0.0.1", {}, None, None, None)["proxies"]


def test_ddgs_debug_uses_the_same_verified_proxy_as_search(monkeypatch):
    from scripts import debug_ddgs

    monkeypatch.setenv("TOR_MODE", "1")
    monkeypatch.setattr(debug_ddgs, "load_dotenv", lambda *_args: None)
    with patch("utils.tor_mode.verify_tor_connectivity") as verify:
        with patch("tools.web_search.DDGS") as client:
            assert debug_ddgs.main() == 0
    verify.assert_called_once()
    assert client.call_args.kwargs["proxy"] == "socks5h://127.0.0.1:9050"
    assert not tor_mode.is_tor_enabled()


def test_linkedin_client_receives_the_configured_proxy(monkeypatch):
    from core.osint import linkedin_api_intel

    monkeypatch.setenv("HTTP_PROXY", "socks5://127.0.0.1:9050")
    monkeypatch.setenv("LINKEDIN_EMAIL", "user@example.test")
    monkeypatch.setenv("LINKEDIN_PASSWORD", "test-password")
    monkeypatch.setattr(linkedin_api_intel, "is_ready", lambda: True)
    with patch.object(linkedin_api_intel, "Linkedin", create=True) as client:
        assert linkedin_api_intel._get_client() is client.return_value
    assert client.call_args.kwargs["proxies"]["https"] == "socks5h://127.0.0.1:9050"


@pytest.mark.asyncio
async def test_regular_proxy_covers_osint_http_and_skips_raw_dns(monkeypatch):
    from core.osint import _common
    from core.osint.ip_intel import IPIntelligence

    monkeypatch.setenv("HTTP_PROXY", "http://127.0.0.1:9050")
    response = requests.Response()
    response.status_code = 200
    response._content = b'{"ok":true}'
    response._content_consumed = True
    intel = IPIntelligence()
    with patch("core.osint.ip_intel.request_provider", return_value=response) as send:
        result = await intel._lookup_service("sample", {"url": "https://example.com/{ip}", "type": "json"}, "8.8.8.8")
        assert result["data"] == {"ok": True}
        assert send.call_args.kwargs["proxies"]["https"] == "http://127.0.0.1:9050"
    with patch("socket.gethostbyaddr") as resolve:
        assert _common.reverse_dns("8.8.8.8") is None
        resolve.assert_not_called()


@pytest.mark.asyncio
async def test_async_fetch_uses_safe_fetcher_with_regular_proxy(monkeypatch):
    from utils.async_utils import AsyncFetcher

    monkeypatch.setenv("HTTP_PROXY", "http://127.0.0.1:9050")
    fetcher = AsyncFetcher(use_safe_fetcher=False)
    with patch.object(fetcher, "_fetch_direct") as direct:
        result = await fetcher.fetch_one(None, "https://example.com")
    direct.assert_not_called()
    assert "requires verified Tor" in result["error"]


@pytest.mark.parametrize("url", ["redis://redis.example", "redis://203.0.113.1", "redis://?host=redis.example"])
def test_redis_in_tor_mode_refuses_network_endpoints_before_connecting(url):
    from utils.redis_utils import connect_redis

    _activate()
    with patch("utils.redis_utils.ConnectionPool.from_url") as create_pool:
        with pytest.raises(ValueError, match="requires Redis on a loopback address"):
            connect_redis("audit test", url)
        create_pool.assert_not_called()


@pytest.mark.parametrize(("url", "needs_tor"), [
    ("http://127.0.0.1:11434", False),
    ("https://ollama.example", True),
])
def test_stop_verifies_tor_only_before_contacting_remote_ollama(url, needs_tor):
    from cli.ollama import stop_ollama_model

    def check_model(_url, _path, _timeout):
        assert tor_mode.is_tor_enabled() is needs_tor
        return {"models": []}

    config = {"tor": {"enabled": True}, "llm": {"model": "demo", "base_url": url}}
    with patch("utils.tor_mode.verify_tor_connectivity") as verify:
        with patch("cli.ollama._ollama_get_json", side_effect=check_model):
            stop_ollama_model(config)
    assert verify.call_count == int(needs_tor)
    assert not tor_mode.is_tor_enabled()


def test_arena_uses_verified_tor_for_networked_judges(monkeypatch):
    from arena import cli

    def judge(_args):
        assert tor_mode.is_tor_enabled()
        return 0

    monkeypatch.setenv("TOR_MODE", "1")
    monkeypatch.setattr(cli, "_cmd_judge_calibrate", judge)
    monkeypatch.setattr("dotenv.load_dotenv", lambda *_args: None)
    with patch("utils.tor_mode.verify_tor_connectivity") as verify:
        assert cli.main(["judge-calibrate"]) == 0
    verify.assert_called_once()
    assert not tor_mode.is_tor_enabled()


class TestVerifyTorConnectivity:
    def test_requires_active_tor_mode(self):
        with pytest.raises(TorConfigurationError):
            tor_mode.verify_tor_connectivity()

    def test_success_returns_exit_ip(self):
        _activate()
        response = MagicMock(status_code=200)
        response.json.return_value = {"IsTor": True, "IP": "185.220.101.5"}
        with patch("utils.http_response.request_provider", return_value=response) as mock_get:
            exit_ip = tor_mode.verify_tor_connectivity()

        assert exit_ip == "185.220.101.5"
        _, kwargs = mock_get.call_args
        assert kwargs["proxies"]["https"] == "socks5h://127.0.0.1:9050"

    def test_non_tor_exit_fails(self):
        _activate()
        response = MagicMock(status_code=200)
        response.json.return_value = {"IsTor": False, "IP": "203.0.113.7"}
        with patch("utils.http_response.request_provider", return_value=response):
            with pytest.raises(TorUnavailableError):
                tor_mode.verify_tor_connectivity()

    def test_unreachable_proxy_fails(self):
        _activate()
        with patch("utils.http_response.request_provider", side_effect=requests.ConnectionError("refused")):
            with pytest.raises(TorUnavailableError, match="unreachable"):
                tor_mode.verify_tor_connectivity()


def test_overlapping_tor_scopes_hold_routing_until_the_last_operation_finishes():
    first_entered, second_entered, first_finished = Event(), Event(), Event()
    config = {"tor": {"enabled": True}}

    def first():
        try:
            with tor_mode.verified_tor_scope(config):
                first_entered.set()
                assert second_entered.wait(5)
        finally:
            first_finished.set()

    def second():
        assert first_entered.wait(5)
        with tor_mode.verified_tor_scope(config):
            second_entered.set()
            assert first_finished.wait(5)
            assert tor_mode.requests_proxies()["https"] == "socks5h://127.0.0.1:9050"

    with patch.object(tor_mode, "_check_tor_exit") as verify, ThreadPoolExecutor(max_workers=2) as pool:
        operations = [pool.submit(first), pool.submit(second)]
        for operation in operations:
            operation.result(timeout=10)

    verify.assert_called_once()
    assert not tor_mode.is_tor_enabled()


def test_interrupted_tor_verification_restores_proxy_environment(monkeypatch):
    monkeypatch.setenv("HTTPS_PROXY", "http://proxy.example:8080")
    with patch.object(tor_mode, "verify_tor_connectivity", side_effect=KeyboardInterrupt):
        with pytest.raises(KeyboardInterrupt):
            tor_mode.initialize_tor_mode({"tor": {"enabled": True}})
    assert not tor_mode.is_tor_enabled()
    assert os.environ["HTTPS_PROXY"] == "http://proxy.example:8080"


def test_persistent_startup_keeps_the_proxy_after_a_standalone_scope():
    config = {"tor": {"enabled": True}}
    with patch.object(tor_mode, "_check_tor_exit") as verify:
        with tor_mode.verified_tor_scope(config):
            tor_mode.initialize_tor_mode(config)
    verify.assert_called_once()
    assert tor_mode.is_tor_enabled()


def test_standalone_scope_rejects_an_unverified_preconfigured_proxy():
    _activate()
    with patch.object(tor_mode, "_check_tor_exit", side_effect=TorUnavailableError("proxy refused")):
        with pytest.raises(TorUnavailableError, match="proxy refused"):
            with tor_mode.verified_tor_scope({}):
                pytest.fail("The operation must not run through an unverified proxy")


def test_a_verified_scope_prevents_switching_or_disabling_the_proxy():
    config = _activate()
    with patch.object(tor_mode, "_check_tor_exit") as verify:
        with tor_mode.verified_tor_scope({}):
            with pytest.raises(TorConfigurationError, match="Cannot change Tor routing"):
                _activate(port=9150)
            with pytest.raises(TorConfigurationError, match="Cannot disable Tor routing"):
                tor_mode.deactivate()
            assert tor_mode.get_tor_config() == config
        with tor_mode.verified_tor_scope({}):
            assert tor_mode.get_tor_config() == config
    verify.assert_called_once()


@pytest.mark.parametrize("client", ["provider", "crawler", "osint", "cloud", "duckduckgo", "wikipedia"])
def test_socks_rejection_does_not_trigger_direct_connection_or_target_dns(monkeypatch, client):
    from utils.http_response import request_provider
    from utils.safe_fetch import SafeFetcher

    if client == "cloud":
        pytest.importorskip("socksio")

    try:
        listener = socket.create_server(("127.0.0.1", 0))
    except PermissionError:
        pytest.skip("This test needs a loopback socket")

    with listener, socket.create_server(("127.0.0.1", 0)) as direct_target, ThreadPoolExecutor(max_workers=1) as pool:
        listener.settimeout(4)
        proxy_address = listener.getsockname()
        direct_port = direct_target.getsockname()[1]
        uses_ddgs = client in {"duckduckgo", "wikipedia"}
        connect = socket.socket.connect
        resolve = socket.getaddrinfo
        destinations = []
        local_lookups = []

        def guarded_connect(sock, address):
            destinations.append(address)
            assert address == proxy_address
            return connect(sock, address)

        def guarded_resolve(host, *args, **kwargs):
            local_lookups.append(host)
            assert host == proxy_address[0]
            return resolve(host, *args, **kwargs)

        def reject_request():
            conn, _address = listener.accept()
            with conn, conn.makefile("rb") as stream:
                conn.settimeout(3)
                version, method_count = stream.read(2)
                assert version == 5 and 0 in stream.read(method_count)
                conn.sendall(b"\x05\x00")
                assert stream.read(4) == b"\x05\x01\x00\x03"
                host = stream.read(stream.read(1)[0])
                port = int.from_bytes(stream.read(2), byteorder="big")
                conn.sendall(b"\x05\x04\x00\x01\x00\x00\x00\x00\x00\x00")
                return host, port

        _activate(port=proxy_address[1])
        monkeypatch.setenv("no_proxy", "localhost" if uses_ddgs else "target.example")
        monkeypatch.setattr(socket.socket, "connect", guarded_connect)
        monkeypatch.setattr(socket, "getaddrinfo", guarded_resolve)
        request = pool.submit(reject_request)
        url = "https://target.example/"

        if client == "provider":
            with pytest.raises(requests.ConnectionError):
                request_provider("GET", url, timeout=2)
        elif client == "crawler":
            fetcher = SafeFetcher(use_robots=False, use_rate_limiting=False)
            assert fetcher.post(url, timeout=2, data=b"test") is None
        elif client == "osint":
            from aiohttp_socks import ProxyError

            from core.osint.ip_intel import IPIntelligence

            async def lookup():
                async with IPIntelligence() as intel:
                    with pytest.raises(ProxyError):
                        await intel._provider_response(url)

            asyncio.run(lookup())
        elif client == "cloud":
            import httpx

            from core.cloud_http import build_cloud_http_client

            with build_cloud_http_client(httpx.Client) as cloud, pytest.raises(httpx.ProxyError):
                cloud.get(url, timeout=2)
        else:
            from ddgs.exceptions import DDGSException

            from tools.web_search import DDGS, ddgs_search_proxy

            with DDGS(proxy=ddgs_search_proxy(), timeout=2) as ddgs:
                engine, = ddgs._get_engines("text", client)
                with pytest.raises(DDGSException):
                    engine.http_client.request(method="GET", url=f"http://localhost:{direct_port}/")

        expected = (b"localhost", direct_port) if uses_ddgs else (b"target.example", 443)
        assert request.result(timeout=5) == expected
        if client == "wikipedia":
            # primp uses native sockets, so monitor the direct destination.
            assert not destinations
            direct_target.settimeout(0.1)
            with pytest.raises(TimeoutError):
                direct_target.accept()
        else:
            assert destinations == [proxy_address]
        assert set(local_lookups) <= {proxy_address[0]}


class TestInitializeTorMode:
    def test_noop_when_disabled(self):
        config = tor_mode.initialize_tor_mode({})
        assert config.enabled is False
        assert tor_mode.is_tor_enabled() is False

    def test_activates_and_verifies_when_enabled(self):
        response = MagicMock(status_code=200)
        response.json.return_value = {"IsTor": True, "IP": "185.220.101.5"}
        with patch("utils.http_response.request_provider", return_value=response):
            config = tor_mode.initialize_tor_mode({"tor": {"enabled": True}})

        assert config.enabled is True
        assert tor_mode.is_tor_enabled() is True

    def test_failed_verification_deactivates_and_raises(self):
        with patch("utils.http_response.request_provider", side_effect=requests.ConnectionError("refused")):
            with pytest.raises(TorUnavailableError):
                tor_mode.initialize_tor_mode({"tor": {"enabled": True}})

        # Fail fast must not leave a half-activated proxy environment behind
        assert tor_mode.is_tor_enabled() is False
        assert "HTTP_PROXY" not in os.environ


class TestLeakGuards:
    """Integration points must route through Tor / skip local DNS when active."""

    def test_safe_fetcher_uses_tor_proxies(self):
        from utils.safe_fetch import SafeFetcher

        fetcher = SafeFetcher(use_proxy=False)
        _activate()
        kwargs: dict = {}
        fetcher._prepare_headers_and_proxy("https://example.com", kwargs)
        assert kwargs["proxies"] == tor_mode.requests_proxies()

    def test_safe_fetcher_tor_overrides_configured_proxy(self):
        os.environ["HTTPS_PROXY"] = "http://corp-proxy:8080"
        from utils.safe_fetch import SafeFetcher

        fetcher = SafeFetcher(use_proxy=True)
        _activate()
        kwargs: dict = {}
        fetcher._prepare_headers_and_proxy("https://example.com", kwargs)
        assert kwargs["proxies"]["https"] == "socks5h://127.0.0.1:9050"

    def test_ssrf_validation_skips_local_dns_in_tor_mode(self):
        from utils.validators import validate_url_ssrf_safe

        _activate()
        with patch("utils.validators._resolve_hostname_with_timeout") as mock_resolve:
            is_safe, error = validate_url_ssrf_safe("https://example.com/page")

        assert is_safe is True
        assert error is None
        mock_resolve.assert_not_called()

    def test_ssrf_validation_still_blocks_dangerous_targets_in_tor_mode(self):
        from utils.validators import validate_url_ssrf_safe

        _activate()
        for url in (
            "ftp://example.com/file",        # non-HTTP scheme
            "http://localhost/admin",        # blocked hostname
            "http://127.0.0.1/admin",        # loopback IP literal
            "http://169.254.169.254/latest", # cloud metadata IP literal
            "http://192.168.1.1/router",     # private IP literal
        ):
            is_safe, _ = validate_url_ssrf_safe(url)
            assert is_safe is False, f"expected {url} to be blocked"

    def test_aiohttp_connector_uses_remote_dns(self):
        pytest.importorskip("aiohttp_socks")
        _activate()
        with patch("aiohttp_socks.ProxyConnector.from_url") as mock_from_url:
            tor_mode.aiohttp_connector()
        mock_from_url.assert_called_once_with("socks5://127.0.0.1:9050", rdns=True)

    def test_email_intel_skips_local_dns(self):
        from core.osint.email_intel import EmailIntelligence

        _activate()
        intel = EmailIntelligence()
        with patch("socket.gethostbyname") as mock_resolve:
            result = intel.check_mx_records("example.com")
        mock_resolve.assert_not_called()
        assert "skipped" in result[0]

    def test_domain_intel_skips_local_address_resolution(self):
        from core.osint.domain_intel import DomainIntelligence

        _activate()
        intel = DomainIntelligence()
        with patch("socket.getaddrinfo") as mock_resolve:
            assert intel._resolve_a_records("example.com") == []
            assert intel._resolve_aaaa_records("example.com") == []
        mock_resolve.assert_not_called()

    def test_domain_intel_skips_dnspython_lookups(self):
        from core.osint.domain_intel import DomainIntelligence

        _activate()
        intel = DomainIntelligence()
        # Guard must short-circuit before dnspython is even imported
        assert intel._resolve_mx_records("example.com") == []
        assert intel._resolve_txt_records("example.com") == []
        assert intel._resolve_ns_records("example.com") == []
        assert intel._resolve_cname_records("example.com") == []

    def test_domain_intel_skips_reverse_dns(self):
        from core.osint.domain_intel import DomainIntelligence

        _activate()
        intel = DomainIntelligence()
        with patch("socket.gethostbyaddr") as mock_resolve:
            assert intel._reverse_dns_lookup("93.184.216.34") is None
        mock_resolve.assert_not_called()

    def test_domain_intel_skips_raw_socket_ssl_check(self):
        from core.osint.domain_intel import DomainIntelligence

        _activate()
        intel = DomainIntelligence()
        with patch("socket.socket") as mock_socket:
            ssl_info = intel._get_ssl_hints("example.com")
        mock_socket.assert_not_called()
        assert ssl_info["port_443_open"] is False
        assert "skipped" in ssl_info["note"]
