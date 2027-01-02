"""SearXNG as a search provider: real HTTP to a local stand-in."""
import json
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from urllib.parse import parse_qs, urlsplit

import pytest

import tools.web_search as web
from tools.search_options import search_options

CONFIG = {"search": {"provider": "searxng", "fallback_providers": [], "region": "de-de", "max_results": 2}}


@pytest.fixture
def instance(monkeypatch):
    seen = []

    class Handler(BaseHTTPRequestHandler):
        status = 200

        def do_GET(self):
            seen.append(urlsplit(self.path))
            body = json.dumps({"results": [
                {"url": f"https://example.com/{i}", "title": f"Hit {i}", "content": "Text"} for i in range(5)
            ]}).encode()
            self.send_response(Handler.status)
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *args):
            pass

    server = HTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    monkeypatch.setenv("SEARXNG_URL", f"http://127.0.0.1:{server.server_port}/")
    monkeypatch.setattr(web, "filter_safe_urls", lambda urls: urls)
    # A proxy must not see requests to the local network.
    monkeypatch.setenv("HTTP_PROXY", "http://127.0.0.1:9")
    yield seen, Handler
    server.shutdown()
    server.server_close()


def test_results_and_preferences(instance):
    seen, _ = instance
    hits = web.search_with_fallback("example", **search_options(CONFIG))
    assert [hit["url"] for hit in hits] == ["https://example.com/0", "https://example.com/1"]
    assert seen[0].path == "/search"
    assert parse_qs(seen[0].query) == {"q": ["example"], "format": ["json"], "safesearch": ["1"], "language": ["de-DE"]}


def test_disabled_json_format_is_explained(instance, caplog):
    instance[1].status = 403
    assert web.search_with_fallback("example", **search_options(CONFIG)) == []
    assert "search.formats" in caplog.text


def test_tor_mode_needs_a_confirmation_for_a_local_instance(instance, monkeypatch, caplog):
    seen, _ = instance
    monkeypatch.setattr(web.tor_mode, "is_tor_enabled", lambda: True)
    assert web.search_with_fallback("example", **search_options(CONFIG)) == []
    assert not seen
    assert "SEARXNG_USES_TOR" in caplog.text
    monkeypatch.setenv("SEARXNG_USES_TOR", "true")
    assert web.search_with_fallback("example", **search_options(CONFIG))


@pytest.mark.parametrize("address", ["http://search.example.com", "ftp://127.0.0.1", "https://user:pw@example.com", "x"])
def test_unsafe_addresses_are_refused(monkeypatch, address):
    monkeypatch.setenv("SEARXNG_URL", address)
    with pytest.raises(web.SearchSetupError):
        web.searxng_search("example")
