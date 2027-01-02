"""IP intelligence: which addresses leave the machine, how service replies are merged and reported."""
import asyncio
import json
from urllib.parse import urlsplit

import pytest

from core.osint import ip_intel
from core.osint.ip_intel import IPIntelligence
from utils.privacy import redact_coordinates, redact_email, redact_ip_address, redact_phone_number

IPINFO = {"city": "Ashburn", "region": "Virginia", "country": "US", "loc": "39.0438,-77.4874",
          "org": "AS14618 Amazon.com, Inc.", "timezone": "America/New_York"}
IPWHOIS = {"success": True, "country": "United States", "country_code": "US", "region": "Virginia", "city": None,
           "latitude": 39.043757, "longitude": -77.487442, "connection": {"isp": "Amazon", "org": "AWS", "asn": 14618},
           "timezone": {"id": "America/New_York"}}


def _lookup(monkeypatch, ip, replies=None, hostname=None):
    """Run lookup_ip with canned provider replies ({service: (status, body)}); returns (result, urls)."""
    intel = IPIntelligence()
    urls = []

    async def provider_response(url, session=None):
        urls.append(url)
        service = {"ipinfo.io": "ipinfo", "ipwho.is": "ipwhois"}[urlsplit(url).hostname]
        status, body = (replies or {}).get(service, (503, b""))
        if isinstance(body, Exception):
            raise body
        return status, body if isinstance(body, bytes) else json.dumps(body).encode(), "utf-8"

    monkeypatch.setattr(intel, "_provider_response", provider_response)
    monkeypatch.setattr(ip_intel, "reverse_dns", lambda address: (hostname, []) if hostname else None)
    return asyncio.run(intel.lookup_ip(ip)), urls, intel


@pytest.mark.parametrize("ip,expected", [
    ("8.8.8.8", (True, "IPv4_Public", "8.8.8.8")),
    (" 10.1.2.3 ", (True, "IPv4_Private", "10.1.2.3")),
    ("224.0.0.1", (True, "IPv4_Multicast", "224.0.0.1")),
    ("100.64.0.1", (True, "IPv4_Reserved", "100.64.0.1")),  # carrier-grade NAT: not routable
    ("2001:4860:4860:0:0:0:0:8888", (True, "IPv6_Public", "2001:4860:4860::8888")),
    ("fe80::1%eth0", (False, "Invalid", "fe80::1%eth0")),
    ("999.1.1.1", (False, "Invalid", "999.1.1.1")),
    ("corp.example", (False, "Invalid", "corp.example")),
])
def test_address_classification(ip, expected):
    assert IPIntelligence().validate_ip(ip) == expected


@pytest.mark.parametrize("ip", ["10.1.2.3", "192.168.0.10", "127.0.0.1", "100.64.0.1", "224.0.0.1", "fd00::1"])
def test_non_public_address_is_never_sent_to_a_lookup_service(monkeypatch, ip):
    result, urls, intel = _lookup(monkeypatch, ip, {"ipinfo": (200, IPINFO)})
    assert urls == []
    assert result["valid"] is True and not result["type"].endswith("_Public")
    assert "no external geolocation" in result["geolocation"]["note"]
    assert "IP Intelligence Report" in intel.format_results(result)


def test_invalid_input_is_rejected_without_a_lookup(monkeypatch):
    result, urls, intel = _lookup(monkeypatch, "1.2.3.4; rm -rf", {"ipinfo": (200, IPINFO)})
    assert urls == [] and result["valid"] is False and result["error"] == "Invalid IP address format"
    assert intel.format_results(result).startswith("❌ Invalid IP address: 1.2.3.4; rm -rf")


def test_public_lookup_merges_services_without_losing_known_values(monkeypatch):
    result, urls, intel = _lookup(
        monkeypatch, "3.80.0.1", {"ipinfo": (200, IPINFO), "ipwhois": (200, IPWHOIS)}, hostname="ec2-3-80-0-1.example.net"
    )
    assert sorted(urls) == ["https://ipinfo.io/3.80.0.1/json", "https://ipwho.is/3.80.0.1"]
    geo = result["geolocation"]
    assert geo["city"] == "Ashburn"  # ipwhois had no city: the earlier value stays
    assert geo["country"] == "United States" and geo["country_code"] == "US"
    assert geo["isp"] == "Amazon" and geo["timezone"] == "America/New_York"
    assert result["security_info"]["classifications"] == ["cloud_hosting"]
    assert result["security_info"]["is_vpn"] is False
    assert result["reverse_dns"] == {"hostname": "ec2-3-80-0-1.example.net", "aliases": []}
    assert result["confidence_score"] == pytest.approx(0.7)  # two services, full geo data, reverse DNS

    report = intel.format_results(result)
    assert "Country: United States (US)" in report and "ISP: Amazon" in report
    assert "Approximate Coordinates: 39.04*, -77.49*" in report
    assert "39.043757" not in report and "77.487442" not in report  # exact position is not shown
    assert "Classifications: cloud_hosting" in report
    assert "2/2 services responded successfully" in report
    assert "Reverse DNS: ec2-3-80-0-1.example.net" in report


def test_error_bodies_and_failed_services_do_not_count_as_data(monkeypatch):
    result, _, intel = _lookup(monkeypatch, "8.8.8.8", {
        "ipinfo": (429, b"slow down"),
        "ipwhois": (200, {"success": False, "message": "Reserved range", "country": "Nowhere"}),
    })
    assert result["geolocation"] == {} and result["confidence_score"] == 0
    assert result["service_results"]["ipinfo"] == {}
    report = intel.format_results(result)
    assert "0/2 services responded successfully" in report
    assert "Nowhere" not in report and "Geolocation" not in report


@pytest.mark.parametrize("body", [b"<html>captcha</html>", TimeoutError("read timed out"), b"[1, 2]"])
def test_unreadable_service_reply_leaves_the_other_service_usable(monkeypatch, body):
    result, _, intel = _lookup(monkeypatch, "8.8.8.8", {"ipinfo": (200, body), "ipwhois": (200, IPWHOIS)})
    assert result["geolocation"]["country"] == "United States"
    assert "1/2 services responded successfully" in intel.format_results(result)


@pytest.mark.parametrize("hostname,flagged", [
    ("vpn3.example.net", True),
    ("tor-exit.example.org", True),
    ("de-proxy.example.com", True),
    ("storage-01.example.net", False),   # "tor" inside a word
    ("monitor.operator.example", False),
    (None, False),
])
def test_vpn_hint_needs_a_whole_hostname_part(monkeypatch, hostname, flagged):
    result, _, intel = _lookup(monkeypatch, "8.8.8.8", {"ipwhois": (200, IPWHOIS)}, hostname=hostname)
    assert result["security_info"]["is_vpn"] is flagged
    assert ("Possible VPN/Proxy detected" in intel.format_results(result)) is flagged


@pytest.mark.parametrize("organization,as_number,cloud", [
    ("AS16509 Amazon.com, Inc.", None, True),
    ("Hetzner Online GmbH", 24940, True),
    ("Hetzner Online GmbH", "AS24940", True),
    ("AS3320 Deutsche Telekom AG", None, False),
    ("16509 Main Street Hosting", None, False),  # a number that is not marked as an AS
    (None, None, False),
])
def test_cloud_hosting_is_recognized_by_as_number_only(monkeypatch, organization, as_number, cloud):
    reply = {"success": True, "country": "X", "connection": {"org": organization, "asn": as_number}}
    result, _, _ = _lookup(monkeypatch, "8.8.8.8", {"ipwhois": (200, reply)})
    assert ("cloud_hosting" in result["security_info"]["classifications"]) is cloud


@pytest.mark.parametrize("score,label", [(95, "✅ Good"), (70, "⚠️ Suspicious"), (31, "⚠️ Suspicious"), (30, "❌ Poor"), (0, "❌ Poor")])
def test_reputation_wording_follows_the_score(score, label):
    report = IPIntelligence().format_results({
        "ip": "8.8.8.8", "valid": True, "analysis_timestamp": 0, "security_info": {"reputation_score": score},
    })
    assert f"Reputation: {label} ({score}/100)" in report


def test_report_without_a_reputation_source_makes_no_reputation_claim(monkeypatch):
    result, _, intel = _lookup(monkeypatch, "8.8.8.8", {"ipwhois": (200, IPWHOIS)})
    assert "Reputation" not in intel.format_results(result)


# --- redaction helpers used in logs and reports ------------------------------------

def test_coordinates_are_rounded_to_the_requested_precision():
    assert redact_coordinates(51.5074, -0.1278) == ("51.51*", "-0.13*")
    assert redact_coordinates(51.5074, -0.1278, precision=0) == ("52*", "-0*")


@pytest.mark.parametrize("ip,keep_prefix,expected", [
    ("192.168.1.100", True, "192.xxx.xxx.xxx"),
    ("192.168.1.100", False, "xxx.xxx.xxx.xxx"),
    ("192.168.1", True, "xxx.xxx.xxx.xxx"),  # malformed input shows nothing
    ("2001:db8::8a2e:370:7334", True, "2001:****:****"),
    ("2001:db8::8a2e:370:7334", False, "****:****:****"),
])
def test_ip_redaction_keeps_at_most_the_first_group(ip, keep_prefix, expected):
    redacted = redact_ip_address(ip, keep_prefix=keep_prefix)
    assert redacted == expected
    assert "168" not in redacted and "db8" not in redacted


@pytest.mark.parametrize("email,expected", [
    ("john.doe@corp.example", "j***@corp.example"),
    ("j@corp.example", "***@corp.example"),
    ("@corp.example", "***@corp.example"),
    ("not an address", "***@***.***"),
])
def test_email_redaction_never_shows_more_than_the_first_character(email, expected):
    assert redact_email(email) == expected


@pytest.mark.parametrize("phone,expected", [
    ("+1-555-123-4567", "+1-***-***-****"),
    ("555-123-4567", "***-***-****"),
    ("+ 49 30 90120000", "***-***-****"),
    ("", "***-***-****"),
])
def test_phone_redaction_keeps_only_a_country_code(phone, expected):
    assert redact_phone_number(phone) == expected
