"""Helpers and tables introduced in the second agent/OSINT refactoring pass."""
import json
from types import SimpleNamespace
from unittest.mock import Mock

from bs4 import BeautifulSoup

from core.adaptive_integration import AdaptiveQueryProcessor
from core.agent.osint_entity_flow import _present
from core.agent.result_flow import MULTI_PAGE_SEARCH_KEYWORDS, ResultFlow
from core.agent.tools_flow import ToolsFlow
from core.osint import compliance as compliance_module
from core.osint import domain_intel
from core.osint.company_intel import CompanyIntelligence
from core.osint.domain_intel import DomainIntelligence
from core.osint.ip_intel import IPIntelligence, _service_geo
from core.osint.phone_intel import PhoneIntelligence
from core.osint.social_intel import SocialIntelligence


def _company() -> CompanyIntelligence:
    return CompanyIntelligence.__new__(CompanyIntelligence)


def test_company_report_sections_limits_and_empty_lines():
    report = _company().format_report({
        "company_name": "Acme",
        "source_count": 2,
        "business_signals": [f"b{i}" for i in range(6)],
        "leadership_signals": [],
        "sources_by_category": {
            "risk": [{"url": "https://acme.com/a", "title": "A", "category": "risk", "snippet": " s "}],
            "profile": [
                {"url": "https://acme.com/a", "title": "dup", "category": "profile"},
                {"url": "https://northdata.de/acme", "title": "Dir", "category": "profile"},
            ],
        },
    }).split("\n")

    assert report[report.index("### Business Description") + 1:][:5] == ["- b0", "- b1", "- b2", "- b3", ""]
    assert "- No leadership information found." in report
    assert "- No strong structure signals found." in report
    assert "- No strong risk signals found." in report
    # profile is listed before risk, duplicates and directory sites are dropped
    assert report[report.index("### Sources") + 1:] == ["1. **[profile] dup**", "   https://acme.com/a"]


def test_company_report_falls_back_to_low_value_sources():
    sources = [{"url": f"https://northdata.de/{i}", "title": str(i)} for i in range(5)]
    report = _company().format_report({"sources_by_category": {"profile": sources}})
    assert [line for line in report.split("\n") if line.startswith("   https")] == [
        "   https://northdata.de/0", "   https://northdata.de/1", "   https://northdata.de/2",
    ]


def test_company_category_tables():
    intel = _company()
    assert intel._build_domain_fallback_query("leadership", "acme.com", "Acme") == (
        'site:acme.com "Acme" CEO CFO Vorstand executive team'
    )
    assert intel._build_domain_fallback_query("other", "acme.com", "Acme") == (
        'site:acme.com "Acme" lawsuit fine sanction compliance'
    )
    assert intel._is_category_relevant("profile", "anything")
    assert intel._is_category_relevant("unknown", "anything")
    assert intel._is_category_relevant("risk", "A Lawsuit was filed")
    assert not intel._is_category_relevant("leadership", "A lawsuit was filed")


def test_company_name_parts_keep_generic_words_only_as_fallback():
    assert CompanyIntelligence._company_name_parts("Acme Systems GmbH") == ["acme"]
    assert CompanyIntelligence._company_name_parts("Global Systems") == ["global", "systems"]
    assert CompanyIntelligence._company_name_parts("AB") == ["ab"]


def test_social_extract_patterns_map_numeric_fields():
    profile = {"raw_data": {}, "verified": False}
    SocialIntelligence._apply_extract_patterns(
        profile,
        "1,234 Followers 7 Following 12 Posts 3 repos karma: lots <b>verified</b> Name: Jane ",
        {
            "followers": r"([\d,]+) Followers",
            "following": r"(\d+) Following",
            "posts": r"(\d+) Posts",
            "repos": r"(\d+) repos",
            "karma": r"karma: (\w+)",
            "verified": r"verified",
            "display_name": r"Name: (\w+ )",
            "missing": r"nothing here",
        },
    )
    assert profile == {
        "follower_count": 1234, "following_count": 7, "post_count": 12, "repos": 3,
        "raw_data": {"karma": "lots"}, "verified": True, "display_name": "Jane",
    }


def test_social_metadata_reads_open_graph_and_twitter_tags():
    soup = BeautifulSoup(
        '<meta property="og:title" content="T"><meta property="og:empty" content="">'
        '<meta name="twitter:card" content="summary"><meta name="description" content="x">'
        '<script type="application/ld+json">{"a": 1}</script>',
        "html.parser",
    )
    metadata = SocialIntelligence.__new__(SocialIntelligence)._extract_metadata(soup, "github")
    assert metadata == {"og_title": "T", "twitter_card": "summary", "structured_data": {"a": 1}}


def test_domain_map_links_and_geolocation_lines():
    intel = DomainIntelligence()
    assert intel._generate_map_links(1.5, 2.5, "a b") == [
        {"service": "Google Maps", "url": "https://www.google.com/maps?q=1.5,2.5"},
        {"service": "OpenStreetMap", "url": "https://www.openstreetmap.org/?mlat=1.5&mlon=2.5&zoom=12"},
        {"service": "Bing Maps", "url": "https://www.bing.com/maps?cp=1.5~2.5&lvl=12"},
        {"service": "Apple Maps", "url": "http://maps.apple.com/?ll=1.5,2.5&q=a%20b"},
    ]
    assert intel._format_geolocation_lines({"latitude": 1, "longitude": 2, "isp": "I", "as": "AS1"}) == [
        "🗺️  Geolocation:", "   Coordinates: 1, 2", "   ISP: I", "   ASN: AS1", "",
    ]


def test_domain_geolocation_failure_keeps_result_shape(monkeypatch):
    import requests

    request = Mock(side_effect=requests.ConnectionError("down"))
    monkeypatch.setattr(domain_intel, "request_provider", request)
    geo = DomainIntelligence()._geolocate_ip("8.8.8.8")
    request.assert_called_once()
    assert list(geo) == [
        "ip", "country", "country_code", "region", "city", "latitude", "longitude",
        "timezone", "isp", "org", "as", "source",
    ]
    assert geo["ip"] == "8.8.8.8" and geo["source"] == "unavailable" and geo["country"] is None


def test_ip_service_geo_tables():
    assert _service_geo("ipinfo", {"city": "B", "loc": "1,2", "org": "O"}) == {
        "city": "B", "region": None, "country": None, "location": "1,2", "organization": "O", "timezone": None,
    }
    assert _service_geo("ipwhois", {"postal": "10115", "is_eu": True})["postal_code"] == "10115"
    assert _service_geo("ip_api", {"org": "O", "as": "AS1", "lat": 1})["as_number"] == "AS1"
    assert _service_geo("unknown", {"city": "B"}) == {}


def test_ip_report_sections():
    report = IPIntelligence().format_results({
        "valid": True, "ip": "8.8.8.8", "type": "IPv4_Public", "confidence_score": 0.5,
        "geolocation": {"country": "US", "isp": "Google", "as_number": "AS15169"},
        "network_info": {"network_range": "8.8.8.0/24"},
        "reverse_dns": {"hostname": "dns.google"},
        "security_info": {"classifications": ["cloud_hosting"], "is_vpn": True, "reputation_score": 50},
        "service_results": {"ipinfo": {"city": "x"}, "ip_api": {"status": "fail"}},
        "analysis_timestamp": 0,
    }).split("\n")
    assert report[:4] == ["🔍 IP Intelligence Report: 8.8.8.8", "=" * 50, "IP Type: IPv4_Public", "Confidence: 50.0%"]
    for line in (
        "  Country: US (N/A)", "  ISP: Google", "  AS Number: AS15169", "  Network Range: 8.8.8.0/24",
        "🔄 Reverse DNS: dns.google", "  Classifications: cloud_hosting", "  ⚠️ Possible VPN/Proxy detected",
        "  Reputation: ⚠️ Suspicious (50/100)", "📊 Data Sources: 1/2 services responded successfully",
    ):
        assert line in report
    assert IPIntelligence()._classify_ip_security("10.0.0.1") == ["private"]


def test_ip_report_names_the_network_without_an_isp_and_prints_no_empty_section():
    network = IPIntelligence._format_network_lines({"organization": "Google LLC", "as_number": "AS15169"}, {})
    assert network == ["\n🌐 Network Information:", "  Organization: Google LLC", "  AS Number: AS15169"]
    private = IPIntelligence().format_results({
        "valid": True, "ip": "10.0.0.1", "type": "IPv4_Private",
        "geolocation": {"note": "Private/Reserved IP - no external geolocation available"},
        "network_info": {"type": "Private/Reserved network"},
    })
    assert "Geolocation:" not in private and "Network Information:" not in private


def test_phone_basic_country_prefixes():
    intel = PhoneIntelligence()
    assert intel._analyze_basic("+49 151 12345678")["country"] == "Germany"
    assert intel._analyze_basic("+1 202 555 0100")["country"] == "USA/Canada"
    assert intel._analyze_basic("+39 06 1234567", region="IT")["country"] == "Region: IT"
    assert intel._analyze_basic("+39 06 1234567")["country"] is None
    assert intel._type_to_string(6) == "voip" and intel._type_to_string(99) == "unknown"


def test_compliance_audit_entries(tmp_path, monkeypatch):
    monkeypatch.setattr(compliance_module, "_hash_query", lambda query: f"hash({query})")
    compliance = compliance_module.OSINTCompliance(log_dir=str(tmp_path))
    compliance._log_query("u", "q", "email_search")
    compliance._log_violation("u", "q", "rate_limit_exceeded")

    query_log, = tmp_path.glob("osint_queries_*.jsonl")
    entry = json.loads(query_log.read_text(encoding="utf-8"))
    assert list(entry) == ["timestamp", "user_id", "query_hash", "query_type", "status"]
    assert entry["query_hash"] == "hash(q)" and entry["status"] == "approved"
    violation = json.loads((tmp_path / "violations.jsonl").read_text(encoding="utf-8"))
    assert list(violation) == ["timestamp", "user_id", "query_hash", "violation_type"]


def test_present_keeps_only_non_empty_entries():
    assert _present({"a": {"x": 1}, "b": {}, "c": 0}, "a", "b", "missing") == {"a": {"x": 1}}


def test_builtin_tool_runner():
    def broken(query):
        raise RuntimeError("down")

    tools = [SimpleNamespace(name="wiki_lookup", func=broken), SimpleNamespace(name="rag_search", func=str.upper)]
    flow = ToolsFlow(SimpleNamespace(tools=tools))
    assert flow.execute_rag_search("q") == "Q"
    assert flow.execute_wiki_search("q", "q") == ""
    assert ToolsFlow(SimpleNamespace(tools=[])).execute_rag_search("q") == ""


def test_multi_result_page_entries(monkeypatch):
    assert {"suche nach", "finde", "kontakt", "nach", "search for", "find "} <= set(MULTI_PAGE_SEARCH_KEYWORDS)

    session = SimpleNamespace(last_search_results=[{"url": "https://a.example/x?token=1", "title": "A"}])
    flow = ResultFlow(SimpleNamespace(session=session))
    assert flow._load_one_result_page(2) is None

    monkeypatch.setattr(flow, "_fetch_and_cache_page", lambda *args, **kwargs: "content")
    assert flow._load_one_result_page(1) == {
        "num": 1, "url": "REDACTED", "title": "A", "content": "content", "ok": True,
    }
    monkeypatch.setattr(flow, "_fetch_and_cache_page", lambda *args, **kwargs: None)
    page = flow._load_one_result_page(1)
    assert page["ok"] is False and page["url"] == "REDACTED" and page["content"].startswith("[Page could not")

    def fail(*args, **kwargs):
        raise RuntimeError("boom")

    monkeypatch.setattr(flow, "_fetch_and_cache_page", fail)
    page = flow._load_one_result_page(1)
    assert page["ok"] is False and page["content"] == "[Error loading page]" and "token=1" not in page["url"]


def test_search_agent_strategy_result():
    processor = AdaptiveQueryProcessor.__new__(AdaptiveQueryProcessor)
    processor.agent = SimpleNamespace(query=lambda q, use_tools: f"{q}:{use_tools}")
    processor.multihop_agent = None
    assert processor._execute_strategy("q", {"use_multihop": False, "use_tools": False}) == {
        "answer": "q:False", "confidence": 0.3,
    }
    failed = processor._execute_strategy("q", {"use_multihop": True})
    assert failed["confidence"] == 0.0 and failed["error"] == "MultiHopReasoningAgent not available"
