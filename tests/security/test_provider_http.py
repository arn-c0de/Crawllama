from functools import partial
from unittest.mock import Mock

import httpx
import pytest
import requests

from core import cloud_http
from utils import http_response, tor_mode


def test_http_sessions_never_apply_ambient_netrc_authentication(tmp_path, monkeypatch):
    netrc = tmp_path / "netrc"
    netrc.write_text("default login ambient password fixture\n", encoding="utf-8")
    netrc.chmod(0o600)
    monkeypatch.setenv("NETRC", str(netrc))

    url = "https://provider.example/"
    bearer = {"Authorization": "Bearer explicit-token"}
    with requests.Session() as ordinary, http_response.NoRedirectSession() as protected:
        assert ordinary.prepare_request(requests.Request("GET", url, headers=bearer)).headers[
            "Authorization"
        ].startswith("Basic ")
        assert "Authorization" not in protected.prepare_request(requests.Request("GET", url)).headers
        assert protected.prepare_request(requests.Request("GET", url, headers=bearer)).headers[
            "Authorization"
        ] == bearer["Authorization"]
        assert protected.prepare_request(requests.Request("GET", url, auth=("explicit", "fixture"))).headers[
            "Authorization"
        ].startswith("Basic ")
        assert protected.prepare_request(requests.Request("GET", "https://explicit:fixture@provider.example/")).headers[
            "Authorization"
        ].startswith("Basic ")


class _ProviderBody(httpx.SyncByteStream):
    def __init__(self, chunks):
        self.chunks = list(chunks)
        self.read_count = 0
        self.closed = False

    def __iter__(self):
        for chunk in self.chunks:
            self.read_count += 1
            yield chunk

    def close(self):
        self.closed = True


@pytest.mark.parametrize(
    ("provider", "client_name", "env"),
    [
        ("openai", "OpenAIClient", "OPENAI_BASE_URL"),
        ("anthropic", "AnthropicClient", "ANTHROPIC_BASE_URL"),
        ("groq", "GroqClient", "GROQ_BASE_URL"),
    ],
)
def test_real_cloud_sdks_do_not_follow_provider_redirects(monkeypatch, provider, client_name, env):
    from core import cloud_llm_client

    sdk = pytest.importorskip(provider)
    monkeypatch.setenv(env, "https://provider.example/")
    body = _ProviderBody([b"redirect should remain unread"])
    handler = Mock(side_effect=lambda request: httpx.Response(
        307,
        headers={
            "Location": "https://outside.example/next", "Content-Encoding": "gzip", "X-Should-Retry": "true",
        },
        stream=body,
    ))
    monkeypatch.setattr(sdk, "DefaultHttpxClient", partial(httpx.Client, transport=httpx.MockTransport(handler)))

    model = getattr(cloud_llm_client, client_name)(api_key="fixture-token")
    try:
        with pytest.raises(sdk.APIStatusError) as error:
            model.generate("sample prompt")
    finally:
        model.close()

    assert error.value.status_code == 307
    handler.assert_called_once()
    request = handler.call_args.args[0]
    assert request.url.host == "provider.example"
    assert request.headers["Accept-Encoding"] == "identity"
    if provider == "anthropic":
        assert request.headers["X-API-Key"] == "fixture-token"
    else:
        assert request.headers["Authorization"] == "Bearer fixture-token"
    assert body.read_count == 0
    assert body.closed


@pytest.mark.parametrize(("chunks", "headers", "error", "reads"), [
    ([b"ab", b"cd"], {}, None, 2),
    ([b"ab", b"cde", b"unused"], {}, "size limit", 2),
    ([b"unused"], {"Content-Encoding": "gzip"}, "unexpected content encoding", 0),
])
def test_cloud_response_budget_applies_before_buffering(monkeypatch, chunks, headers, error, reads):
    monkeypatch.setattr(cloud_http, "_REPLY_LIMIT", 4)
    body = _ProviderBody(chunks)
    transport = httpx.MockTransport(lambda request: httpx.Response(200, headers=headers, stream=body))
    with cloud_http.build_cloud_http_client(partial(httpx.Client, transport=transport)) as client:
        if error is None:
            assert client.get("https://provider.example/").content == b"abcd"
        else:
            with pytest.raises(ValueError, match=error):
                client.get("https://provider.example/")
    assert body.read_count == reads
    assert body.closed


def test_direct_cloud_transport_preserves_local_http_and_rejects_remote_cleartext():
    handler = Mock(side_effect=lambda request: httpx.Response(200, text="ok"))
    transport = httpx.MockTransport(handler)
    with cloud_http.build_cloud_http_client(partial(httpx.Client, transport=transport)) as client:
        with pytest.raises(ValueError, match="require HTTPS"):
            client.post("http://provider.example/", content=b"sample prompt")
        with pytest.raises(ValueError, match="outside the endpoint URL"):
            client.get("https://name:fixture@provider.example/")
        for host in ("localhost", "127.0.0.1", "[::1]"):
            assert client.get(f"http://{host}/").text == "ok"
    assert [call.args[0].url.host for call in handler.call_args_list] == ["localhost", "127.0.0.1", "::1"]


def test_cloud_transport_in_tor_mode_requires_tls_and_passes_the_explicit_proxy(monkeypatch):
    monkeypatch.setattr(tor_mode, "_active_config", tor_mode.TorConfig(enabled=True, socks_host="::1"))
    handler = Mock(side_effect=lambda request: httpx.Response(200, text="ok"))
    factory = Mock(side_effect=lambda proxy, **options: httpx.Client(
        transport=httpx.MockTransport(handler), **options,
    ))
    with cloud_http.build_cloud_http_client(factory) as client:
        with pytest.raises(ValueError, match="require HTTPS"):
            client.get("http://localhost/")
        assert client.get("https://provider.example/").text == "ok"
    assert factory.call_args.kwargs["proxy"] == "socks5h://[::1]:9050"
    handler.assert_called_once()


def test_cloud_sdk_setup_closes_transport_if_credentials_are_unusable():
    sdk = Mock(side_effect=ValueError("invalid configuration"))
    with pytest.raises(ValueError, match="invalid configuration"):
        cloud_http.create_cloud_sdk(sdk, httpx.Client)
    assert sdk.call_args.kwargs["http_client"].is_closed


@pytest.mark.parametrize("status, limit, expected", [
    (302, 4, b""),
    (200, 4, b"data"),
    (200, 3, None),
])
def test_fixed_provider_bounds_decoded_response_and_disables_redirects(monkeypatch, status, limit, expected):
    response = requests.Response()
    response.status_code = status
    response.headers["Location"] = "https://redirect.example/"
    response.raw = Mock()
    response.raw._original_response = None
    response.raw.stream.return_value = iter([b"da", b"ta"])
    send = Mock(return_value=response)
    monkeypatch.setattr(requests.adapters.HTTPAdapter, "send", send)
    monkeypatch.setattr(http_response, "PROVIDER_BODY_LIMIT", limit)

    if expected is None:
        with pytest.raises(requests.RequestException, match="size limit"):
            http_response.request_provider("GET", "https://provider.example/", timeout=1)
        response.raw.close.assert_called_once()
    else:
        result = http_response.request_provider("GET", "https://provider.example/", timeout=1)
        assert result.content == expected

    send.assert_called_once()
    if status == 302:
        response.raw.stream.assert_not_called()


def test_wikimedia_targets_https_and_validates_language(monkeypatch):
    from utils import wikimedia

    response = Mock(status_code=200)
    response.json.side_effect = [
        {"query": {"search": [{"title": "A test"}]}},
        {"query": {"pages": [{"title": "A test", "extract": "An example."}]}},
    ]
    request = Mock(return_value=response)
    monkeypatch.setattr(wikimedia, "request_provider", request)
    with pytest.raises(ValueError, match="language"):
        wikimedia.wiki_search("subject", lang="en.example")
    request.assert_not_called()
    assert wikimedia.wiki_search("subject", lang="DE") == ["A test"]
    page = wikimedia.wiki_page("A test", lang="de", characters=300)
    assert page.content == "An example."
    assert page.url == "https://de.wikipedia.org/wiki/A_test"
    assert all(call.args == ("GET", "https://de.wikipedia.org/w/api.php") for call in request.call_args_list)
    assert request.call_args_list[1].kwargs["params"]["exchars"] == 300


def test_proxy_validation_rejects_missing_authentication_without_reading_body(monkeypatch, caplog):
    from utils.proxy_validator import ProxyValidator

    response = requests.Response()
    response.status_code = 407
    response.raw = Mock(_original_response=None)
    monkeypatch.setattr(requests.adapters.HTTPAdapter, "send", Mock(return_value=response))
    validator = ProxyValidator()
    validator.proxies = {"https": "http://proxy.example/?token=private-value"}
    assert validator.validate_proxies() == {"https": False}
    response.raw.stream.assert_not_called()
    assert "private-value" not in caplog.text
