"""SSRF / internal recon via OSINT domain analysis (/osint/query domain:...)."""
import socket
from unittest.mock import patch

import pytest

from core.osint.domain_intel import DomainIntelligence


@pytest.fixture
def intel(monkeypatch):
    monkeypatch.setattr("core.osint._common.is_tor_enabled", lambda: False)
    return DomainIntelligence()


def _forbid(*_args, **_kwargs):
    raise AssertionError("no further lookup may run for an internal target")


@pytest.mark.parametrize("domain,resolved", [
    ("10.0.0.15", "10.0.0.15"),
    ("127.0.0.10", "127.0.0.10"),
    ("db.corp.internal", "192.168.1.20"),
    ("127.0.0.1.nip.io", "127.0.0.1"),
    ("metadata.example", "100.100.100.200"),
])
def test_internal_targets_get_no_lookups(intel, domain, resolved):
    with patch.object(intel, "_resolve_a_records", return_value=[resolved]), \
         patch.object(intel, "_resolve_aaaa_records", return_value=[]), \
         patch.object(intel, "_collect_dns_records", side_effect=_forbid), \
         patch.object(intel, "_reverse_dns_lookup", side_effect=_forbid), \
         patch.object(intel, "_geolocate_ip", side_effect=_forbid), \
         patch("socket.socket", side_effect=_forbid):
        result = intel.analyze_domain(domain)

    assert result["valid"] is False
    assert result["ips"] == []
    assert any("private or reserved" in e for e in result["errors"])


def test_ssl_probe_connects_to_validated_ip_not_name(intel):
    connected = []

    class FakeSocket:
        def __init__(self, family, _type):
            self.family = family

        def settimeout(self, _t):
            pass

        def connect_ex(self, address):
            connected.append(address)
            return 0

        def close(self):
            pass

    with patch("socket.socket", FakeSocket):
        info = intel._get_ssl_hints("example.com", "93.184.216.34")
    assert connected == [("93.184.216.34", 443)]
    assert info["port_443_open"] is True


def test_ssl_probe_refuses_internal_ip(intel):
    with patch("socket.socket", side_effect=_forbid):
        info = intel._get_ssl_hints("example.com", "10.1.2.3")
    assert info["port_443_open"] is False


def test_ssl_probe_without_ip_validates_resolution(intel):
    with patch("utils.validators._resolve_hostname_with_timeout",
               return_value=[(socket.AF_INET, None, None, None, ("192.168.0.1", 0))]), \
         patch("socket.socket", side_effect=_forbid):
        info = intel._get_ssl_hints("rebind.example")
    assert info["port_443_open"] is False


def test_addressless_domain_skips_secondary_records(intel):
    with patch.object(intel, "_resolve_a_records", return_value=[]), \
         patch.object(intel, "_resolve_aaaa_records", return_value=[]), \
         patch.object(intel, "_collect_dns_records", side_effect=_forbid), \
         patch.object(intel, "_collect_reverse_dns", side_effect=_forbid):
        result = intel.analyze_domain("missing.example")
    # Syntactically valid (and valid in Tor mode, where nothing resolves
    # locally), but no internal-zone records are looked up.
    assert result["valid"] is True
    assert result["ips"] == [] and result["mx_records"] == []
    assert "No public address" in intel.format_results(result)


def test_private_domain_is_not_valid(intel):
    with patch.object(intel, "_resolve_a_records", return_value=["10.0.0.5"]), \
         patch.object(intel, "_resolve_aaaa_records", return_value=[]), \
         patch.object(intel, "_collect_dns_records", side_effect=_forbid):
        result = intel.analyze_domain("intranet.example")
    assert result["valid"] is False
    assert "private or reserved" in intel.format_results(result)


def test_private_mx_host_is_not_reported():
    from core.osint.email_intel import EmailIntelligence

    def resolve(host, dns_timeout=2.0):
        return None if host == "mx.intranet.example" else ["93.184.216.34"]

    with patch("core.osint.email_intel.resolve_public_addresses", side_effect=resolve), \
         patch.object(EmailIntelligence, "_query_mx", return_value=["10 mx.intranet.example"]):
        assert EmailIntelligence().check_mx_records("example.com") == []


def test_private_email_domain_skips_mx():
    from core.osint.email_intel import EmailIntelligence

    with patch("utils.validators._resolve_hostname_with_timeout",
               return_value=[(socket.AF_INET, None, None, None, ("192.168.0.1", 0))]), \
         patch.object(EmailIntelligence, "_query_mx") as query:
        assert EmailIntelligence().check_mx_records("private.example") == []
        query.assert_not_called()
