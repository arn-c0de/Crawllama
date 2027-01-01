"""Local responses for integration tests that otherwise depend on external services."""
import socket
from unittest.mock import Mock

import pytest


@pytest.fixture
def domain_services(monkeypatch, live_services):
    """Run the parsers, address checks and formatters against fixed service responses."""
    if live_services:
        return

    def addresses(host, port, family=socket.AF_UNSPEC, *args, **kwargs):
        if host not in {"google.com", "example.com", "github.com", "mail.example.com"}:
            raise socket.gaierror(socket.EAI_NONAME, "Unknown test host")
        if family == socket.AF_INET6:
            return []
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", port or 0))]

    monkeypatch.setattr(socket, "getaddrinfo", addresses)
    monkeypatch.setattr(socket, "gethostbyaddr", lambda ip: ("host.example.com", [], [ip]))
    monkeypatch.setattr(socket.socket, "connect_ex", lambda self, address: 0)
    response = Mock(status_code=200)
    response.json.return_value = {"success": True, "country": "Test", "latitude": 52.5, "longitude": 13.4}
    monkeypatch.setattr("core.osint.domain_intel.request_provider", Mock(return_value=response))

    try:
        import dns.resolver
        import dns.rrset
    except ImportError:
        # The production resolver handles the optional dependency being absent.
        return

    def records(self, domain, kind):
        data = {"MX": "10 mail.example.com.", "TXT": '"test"', "NS": "ns.example.com."}
        if kind not in data:
            raise dns.resolver.NoAnswer()
        return dns.rrset.from_text(domain, 60, "IN", kind, data[kind])

    monkeypatch.setattr(dns.resolver.Resolver, "resolve", records)
