"""The common IntelModule interface and the table that drives OSINTTool."""
import asyncio
from functools import partial
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest

from core.osint import social_intel
from core.osint.module import INTEL_MODULES, IntelModule, intel_module, intel_module_class
from core.osint.query_parser import OSINTQueryParser
from core.osint.social_intel import SocialIntelligence, _format_platform_entry
from tools import osint_formatting, osint_tool
from tools.osint_tool import OSINTTool

# Query type -> (own entry point, own report method)
_OWN_NAMES = {
    "email_intelligence": ("analyze_email", None),
    "phone_intelligence": ("analyze_phone", None),
    "domain_intelligence": ("analyze_domain", "format_results"),
    "ip_intelligence": ("lookup_ip", "format_results"),
    "social_intelligence": ("analyze_username", "generate_social_report"),
    "company_intelligence": ("analyze_company", "format_report"),
}


def test_registry_covers_every_module():
    assert set(INTEL_MODULES) == set(_OWN_NAMES)
    with pytest.raises(KeyError):
        intel_module_class("general_search")


@pytest.mark.parametrize("query_type", sorted(_OWN_NAMES))
def test_modules_implement_the_protocol_and_keep_their_names(query_type):
    cls = intel_module_class(query_type)
    assert cls.__name__ == INTEL_MODULES[query_type][1]
    assert isinstance(intel_module(query_type), IntelModule)
    assert not asyncio.iscoroutinefunction(cls.analyze)
    for name in filter(None, _OWN_NAMES[query_type]):
        assert callable(getattr(cls, name))


def test_options_reach_the_constructor():
    assert intel_module("company_intelligence", config={"osint": {"x": 1}}).config == {"osint": {"x": 1}}


@pytest.mark.parametrize(("query_type", "own_analyze", "own_format"), [
    ("domain_intelligence", "analyze_domain", "format_results"),
    ("company_intelligence", "analyze_company", "format_report"),
    ("email_intelligence", "analyze_email", None),
    ("phone_intelligence", "analyze_phone", None),
])
def test_sync_adapters_delegate(monkeypatch, query_type, own_analyze, own_format):
    module = intel_module(query_type)
    monkeypatch.setattr(module, own_analyze, lambda target: {"target": target})
    assert module.analyze("x") == {"target": "x"}
    if own_format:
        monkeypatch.setattr(module, own_format, lambda result: f"report {result['target']}")
        assert module.format({"target": "x"}) == "report x"


def test_async_adapters_run_the_lookup_to_completion(monkeypatch):
    ip = intel_module("ip_intelligence")
    monkeypatch.setattr(ip, "lookup_ip", AsyncMock(return_value={"ip": "192.0.2.1"}))
    assert ip.analyze("192.0.2.1") == {"ip": "192.0.2.1"}
    ip.lookup_ip.assert_awaited_once_with("192.0.2.1")
    assert ip.format({"valid": False, "ip": "x", "error": "bad"}) == ip.format_results(
        {"valid": False, "ip": "x", "error": "bad"}
    )

    social = intel_module("social_intelligence")
    monkeypatch.setattr(social, "analyze_username", AsyncMock(return_value={"username": "bob"}))
    assert social.analyze("bob") == {"username": "bob"}
    social.analyze_username.assert_awaited_once_with("bob", None)


def test_async_adapter_works_inside_a_running_loop(monkeypatch):
    ip = intel_module("ip_intelligence")
    monkeypatch.setattr(ip, "lookup_ip", AsyncMock(return_value={"ip": "192.0.2.1"}))

    async def caller():
        return ip.analyze("192.0.2.1")

    assert asyncio.run(caller()) == {"ip": "192.0.2.1"}


def test_email_and_phone_reports_use_the_shared_layout():
    email = intel_module("email_intelligence").format({"email": "a@x.example", "valid": False})
    assert email == "═══ Email Intelligence ═══\n\n**Email:** a@x.example\n**Valid:** ✗ False"
    phone = intel_module("phone_intelligence").format({"input": "123", "valid": False})
    assert phone == "\n═══ Phone Intelligence ═══\n\n**Phone:** 123\n**Valid:** ✗ False"


def test_tool_table_names_registered_query_types():
    kinds = osint_tool._INTEL_KINDS
    assert [kind.key for kind in kinds] == ["email", "phone", "domain", "ip", "social"]
    assert {kind.query_type for kind in kinds} <= set(INTEL_MODULES)
    # The tool holds the module of each row as "<key>_intel"
    tool = OSINTTool(llm_client=None)
    for kind in kinds:
        assert isinstance(tool._module(kind), intel_module_class(kind.query_type))


class _RecordingTool(OSINTTool):
    """OSINTTool whose modules and compliance check only record the order of their calls."""

    def __init__(self, denied=(), failing=()):
        self.calls = []
        self.denied = set(denied)
        self.failing = set(failing)
        for kind in osint_tool._INTEL_KINDS:
            setattr(self, f"{kind.key}_intel", SimpleNamespace(analyze=partial(self._record, kind.key)))

    def _record(self, *call):
        self.calls.append(call)
        if call[-1] in self.failing:
            raise RuntimeError("boom")
        return {"call": call}

    def analyze_emails_batch(self, emails, user_id="default", precomputed=None):
        return self._record("emails", tuple(emails), user_id, tuple(precomputed or ()))

    def analyze_phones_batch(self, phones, region=None, user_id="default", precomputed=None):
        return self._record("phones", tuple(phones), user_id, tuple(precomputed or ()))

    def _compliance_denial(self, value, user_id, query_type):
        self.calls.append(("check", value, user_id, query_type))
        return {"error": "Query not allowed", "reason": "limit"} if value in self.denied else None


def _social(username, call=None):
    """The tool's result around a recorded social analysis."""
    return {
        "username": username,
        "platforms_found": 0,
        "total_platforms": 0,
        "social_intelligence": {"call": call or ("social", username)},
    }


def _collect(query, query_type, **options):
    tool = _RecordingTool(**options)
    found = tool._collect_intelligence(OSINTQueryParser().parse(query), query_type, "u")
    return tool, found


def test_collect_single_values_in_table_order():
    tool, found = _collect(
        "email:a@x.example phone:+493090120000 domain:x.example ip:192.0.2.1", "email_intelligence"
    )
    assert list(found) == ["email", "phone", "domain", "ip"]
    assert tool.calls == [
        ("check", "a@x.example", "u", "email_search"),
        ("email", "a@x.example"),
        ("check", "+493090120000", "u", "phone_search"),
        ("phone", "+493090120000"),
        # The first domain uses the slot process_query reserved
        ("domain", "x.example"),
        ("check", "192.0.2.1", "u", "ip_search"),
        ("ip", "192.0.2.1"),
    ]


def test_collect_email_batch_reuses_the_first_result():
    tool, found = _collect("email:a@x.example, b@x.example", "email_intelligence")
    assert list(found) == ["email", "email_batch"]
    assert tool.calls[2] == ("emails", ("a@x.example", "b@x.example"), "u", ("a@x.example",))
    assert found["email"] == {"call": ("email", "a@x.example")}


def test_collect_denied_first_value_is_not_reused_by_the_batch():
    tool, found = _collect("email:a@x.example, b@x.example", "email_intelligence", denied={"a@x.example"})
    assert found["email"] == {"error": "Query not allowed", "reason": "limit"}
    assert tool.calls == [
        ("check", "a@x.example", "u", "email_search"),
        ("emails", ("a@x.example", "b@x.example"), "u", ()),
    ]


def test_collect_phone_batch_reuses_the_first_result():
    tool, found = _collect("phone:+493090120000, +49405550100", "phone_intelligence")
    assert list(found) == ["phone", "phone_batch"]
    assert tool.calls[2] == ("phones", ("+493090120000", "+49405550100"), "u", ("+493090120000",))


def test_collect_further_domains_take_their_own_slot():
    tool, found = _collect("domain:x.example, y.example, x.example", "domain_intelligence")
    assert list(found) == ["domain", "domain_batch"]
    assert tool.calls == [
        ("domain", "x.example"),
        ("check", "y.example", "u", "general_osint"),
        ("domain", "y.example"),
    ]


def test_collect_auto_detected_ip_uses_the_query_text():
    tool, found = _collect("192.0.2.1", "ip_intelligence")
    assert found == {"ip": {"call": ("ip", "192.0.2.1")}}
    assert tool.calls == [("ip", "192.0.2.1")]


def test_collect_reports_a_failed_auto_detected_ip_and_raises_for_a_named_one():
    tool, found = _collect("192.0.2.1", "ip_intelligence", failing={"192.0.2.1"})
    assert found == {"ip": {"error": "IP intelligence search failed: boom", "ip": "192.0.2.1"}}
    with pytest.raises(RuntimeError, match="boom"):
        _collect("ip:192.0.2.1", "ip_intelligence", failing={"192.0.2.1"})


def test_collect_social_only_for_a_social_query():
    tool, found = _collect("username:bob, alice, carol", "social_intelligence", denied={"alice"})
    assert found == {
        "social": _social("bob"),
        "social_batch": [{"error": "Query not allowed", "reason": "limit"}, _social("carol")],
    }
    assert tool.calls == [
        ("social", "bob"),
        ("check", "alice", "u", "social_search"),
        ("check", "carol", "u", "social_search"),
        ("social", "carol"),
    ]

    # Without a username field the handle comes from the query text, unchecked
    tool, found = _collect("@bob", "social_intelligence")
    assert (found, tool.calls) == ({"social": _social("bob")}, [("social", "bob")])

    tool, found = _collect("username:bob", "social_intelligence", failing={"bob"})
    assert found == {"social": {"error": "Social intelligence search failed: boom", "username": "bob"}}

    # An e-mail query that also names a user stays an e-mail query
    tool, found = _collect("email:a@x.example username:bob", "email_intelligence")
    assert list(found) == ["email"]


def test_collect_nothing_for_a_plain_search():
    tool, found = _collect("python tutorials", "general_search")
    assert (found, tool.calls) == ({}, [])


def test_sections_render_through_the_module_format(monkeypatch):
    for query_type in ("email_intelligence", "phone_intelligence", "domain_intelligence", "ip_intelligence"):
        monkeypatch.setattr(intel_module_class(query_type), "format", lambda self, result: f"report {result['x']}")
    lines = osint_formatting._format_intelligence_sections({"intelligence": {
        "email": {"x": "e"}, "phone": {"x": "p"}, "domain": {"x": "d"}, "domain_batch": [{"x": "d2"}],
        "ip": {"x": "i"}, "ip_batch": [{"x": "i2"}, {"error": "IP intelligence search failed: boom", "ip": "z"}],
    }})
    assert lines == [
        "report e", "", "report p", "", "report d", "report d2", "report i", "report i2",
        "❌ IP Analysis Error: IP intelligence search failed: boom",
    ]


def test_public_entry_points_wrap_the_protocol_path():
    tool = _RecordingTool(denied={"192.0.2.9"})
    assert tool.analyze_email("a@x.example", "u") == {"call": ("email", "a@x.example")}
    assert tool.analyze_domain("x.example", "u") == {"call": ("domain", "x.example")}
    assert tool.analyze_domain("y.example", "u", _reserved=True) == {"call": ("domain", "y.example")}
    assert tool.analyze_ip("192.0.2.1", "u") == {"call": ("ip", "192.0.2.1")}
    assert tool.analyze_ip("192.0.2.9", "u") == {"error": "Query not allowed", "reason": "limit"}
    assert tool.calls == [
        ("check", "a@x.example", "u", "email_search"),
        ("email", "a@x.example"),
        ("check", "x.example", "u", "general_osint"),
        ("domain", "x.example"),
        ("domain", "y.example"),
        ("check", "192.0.2.1", "u", "ip_search"),
        ("ip", "192.0.2.1"),
        ("check", "192.0.2.9", "u", "ip_search"),
    ]


def test_phone_batch_passes_a_region_to_the_module():
    tool = _RecordingTool()
    tool.phone_intel = Mock()
    tool.phone_intel.analyze.return_value = tool.phone_intel.analyze_phone.return_value = {"valid": False}
    OSINTTool.analyze_phones_batch(tool, ["1"])
    tool.phone_intel.analyze.assert_called_once_with("1")
    OSINTTool.analyze_phones_batch(tool, ["2"], region="DE")
    tool.phone_intel.analyze_phone.assert_called_once_with("2", region="DE")


def test_platform_entry_is_a_list_of_lines():
    assert _format_platform_entry({
        "platform": "github",
        "url": "https://github.com/bob",
        "success_method": "method_1_github.com",
        "profile_data": {"verified": True, "display_name": "Bob", "follower_count": 1234},
    }) == [
        "├─ GITHUB: https://github.com/bob",
        "│  ├─ ✅ VERIFIED ACCOUNT",
        "│  ├─ 👤 Name: Bob",
        "│  ├─ 👥 Followers: 1,234",
        "│  └─ 🔧 Detection Method: method_1_github.com",
    ]
    assert _format_platform_entry({"platform": "x", "url": "u", "methods_tried": ["a", "b"]}) == [
        "├─ X: u",
        "│  └─ 🔧 Methods Tried: 2",
    ]


def test_social_report_text(monkeypatch):
    monkeypatch.setattr(social_intel.time, "strftime", lambda fmt: "2027-01-02 03:04:05")
    social = SocialIntelligence()
    social.linkedin_api_ready = False
    report = social.format({
        "username": "bob",
        "platforms_found": [{"platform": "github", "url": "https://github.com/bob", "methods_tried": ["m"]}],
        "platforms_unchecked": ["reddit"],
        "variations": [{"variation": "bob_", "platform": "twitter", "profile_data": {"url": "https://x.com/bob_"}}],
        "summary": {
            "total_platforms_checked": 12,
            "platforms_with_presence": 1,
            "confidence_score": 8.333,
            "risk_indicators": ["Many accounts"],
        },
    })
    assert report == """
╔══════════════════════════════════════════════════════════════╗
║                 SOCIAL MEDIA INTELLIGENCE REPORT            ║
╚══════════════════════════════════════════════════════════════╝

🎯 Target Username: bob
📅 Analysis Date: 2027-01-02 03:04:05
🔍 Analysis Depth: Enhanced Free Scraping (No API Keys Required)

📊 SUMMARY:
├─ Platforms Found: 1/12
├─ Confidence Score: 8.3%
├─ Detection Methods: Multiple URL checking, HTML parsing, metadata extraction
└─ Risk Level: 🟡 MEDIUM

🌐 PLATFORMS WITH PRESENCE:
├─ GITHUB: https://github.com/bob
│  └─ 🔧 Methods Tried: 1
├─ ❔ No answer from: reddit

🔄 USERNAME VARIATIONS FOUND:
├─ bob_ on twitter: https://x.com/bob_

⚠️  RISK INDICATORS:
├─ Many accounts

🔧 TECHNICAL DETAILS:
├─ Total Detection Attempts: 1
├─ Robots.txt Compliance: ✅ Checked
├─ HTML Parsing: ✅ BeautifulSoup + Regex
├─ Metadata Extraction: ✅ OpenGraph + Twitter Cards
└─ Alternative URLs: ✅ Multiple endpoints per platform

💡 RECOMMENDATIONS:
└─ Use OSINT tools for deeper investigation
"""


def test_probe_methods_are_named_after_the_host(monkeypatch):
    social = SocialIntelligence()
    social.linkedin_api_ready = False
    monkeypatch.setattr(social, "_probe_profile_url", AsyncMock(return_value=False))
    result = asyncio.run(social._check_platform_presence("bob", "github"))
    assert result["methods_tried"] == ["method_1_github.com", "method_2_api.github.com"]
