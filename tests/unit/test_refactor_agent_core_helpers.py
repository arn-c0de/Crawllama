"""Helpers introduced while refactoring the agent core."""
from types import SimpleNamespace
from unittest.mock import Mock, call

from core.adaptive_integration import AdaptiveQueryProcessor
from core.agent import osint_flow
from core.agent.osint_entity_flow import EntityOSINTMixin, _format_or_fallback
from core.agent.osint_flow import OSINTComponents, OSINTFlow
from core.agent.tools_flow import ToolsFlow
from core.langgraph_agent import MultiHopReasoningAgent


def _parsed(**fields):
    names = (
        "email", "phone", "domain", "ip", "username", "forget_type", "forget_value",
        "site", "inurl", "intext", "intitle", "filetype",
    )
    return SimpleNamespace(**{name: fields.get(name) for name in names})


def _osint_flow(components, parsed):
    flow = OSINTFlow(SimpleNamespace())
    flow._initialize_osint_components = lambda: components
    flow._parse_osint_query = lambda parser, query: parsed
    flow._check_osint_compliance = lambda *args: None
    flow._append_usage_stats = lambda compliance: ["stats"]
    return flow


def test_osint_entities_are_processed_in_report_order(monkeypatch):
    monkeypatch.setattr(osint_flow.telemetry, "tool_span", lambda *a, **k: _NullSpan())
    components = OSINTComponents(parser=object(), compliance=object())
    flow = _osint_flow(components, _parsed(username="bob", ip="1.1.1.1", email="a@b.de"))
    flow._optional_component = Mock(side_effect=["E", "I", "U"])
    flow._process_email_intelligence = lambda value, intel: [f"email:{value}:{intel}"]
    flow._process_ip_intelligence = lambda value, intel: [f"ip:{value}:{intel}"]
    flow._process_username_intelligence = lambda value, intel: [f"user:{value}:{intel}"]

    assert flow.handle_osint_query("q").split("\n") == [
        "email:a@b.de:E", "ip:1.1.1.1:I", "user:bob:U", "stats",
    ]
    assert flow._optional_component.call_args_list == [
        call("EmailIntelligence"), call("IPIntelligence"), call("SocialIntelligence"),
    ]


def test_blocked_query_does_not_initialize_optional_components():
    components = OSINTComponents(parser=object(), compliance=object())
    flow = _osint_flow(components, _parsed(domain="example.org"))
    flow._check_osint_compliance = lambda *args: "blocked"
    flow._optional_component = Mock()
    assert flow.handle_osint_query("q") == "blocked"
    flow._optional_component.assert_not_called()


def test_osint_entity_without_component_is_skipped(monkeypatch):
    monkeypatch.setattr(osint_flow.telemetry, "tool_span", lambda *a, **k: _NullSpan())
    components = OSINTComponents(parser=object(), compliance=object())  # email init failed
    flow = _osint_flow(components, _parsed(email="a@b.de"))
    flow._optional_component = Mock(return_value=None)

    assert flow.handle_osint_query("q") == "No OSINT operators detected or processed.\nstats"


class _NullSpan:
    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


def test_format_or_fallback_uses_fallback_on_error_or_empty_output():
    def broken(result):
        raise RuntimeError("boom")

    assert _format_or_fallback(lambda r: "formatted", {}, lambda r: ["fb"]) == ["formatted"]
    assert _format_or_fallback(lambda r: "", {}, lambda r: ["fb"]) == ["fb"]
    assert _format_or_fallback(broken, {}, lambda r: ["fb"]) == ["fb"]


def test_entity_fallback_lines():
    assert EntityOSINTMixin._domain_fallback_lines({"valid": False}, "x.de") == [
        "**Domain:** x.de", "**Valid:** ✗ False",
    ]
    assert EntityOSINTMixin._ip_fallback_lines(
        {"valid": True, "ip": "1.1.1.1", "geolocation": {"country": "AU", "isp": "ISP"}}, "1.1.1.1"
    ) == [
        "**IP:** 1.1.1.1", "**Valid:** ✓ True", "**Type:** Unknown",
        "**Location:** Unknown, AU", "**ISP:** ISP", "**Confidence:** 0.00",
    ]


def test_decide_tool_by_wording_distinguishes_no_tool_from_undecided():
    flow = ToolsFlow(SimpleNamespace(tools=[]))
    assert flow._decide_tool_by_wording("Was ist 2 + 2?") == (True, None)
    assert flow._decide_tool_by_wording("search the web for llamas") == (True, "web_search")
    assert flow._decide_tool_by_wording("Wer schrieb den Steppenwolf") == (False, None)


def test_clamp_hops():
    ceiling = MultiHopReasoningAgent.MAX_HOPS_CEILING
    assert MultiHopReasoningAgent._clamp_hops(0) == 1
    assert MultiHopReasoningAgent._clamp_hops(3) == 3
    assert MultiHopReasoningAgent._clamp_hops(ceiling + 5) == ceiling


def test_estimate_confidence_error_wording_only_counts_at_the_start():
    processor = AdaptiveQueryProcessor.__new__(AdaptiveQueryProcessor)
    filler = "This is a perfectly ordinary and rather long answer about HTTP. " * 3
    assert processor._estimate_confidence("Sorry, that did not work out at all.") == 0.4
    assert processor._estimate_confidence(filler + "A 404 is an error code.") == 0.85
    assert processor._estimate_confidence(filler + "It might rain.") == 0.6
