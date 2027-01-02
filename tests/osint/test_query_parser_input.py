"""OSINT operators as people type them: quotes, lists, spaces and ports."""
import pytest

from core.agent.constants import has_osint_operators
from core.agent.osint_flow import OSINTFlow
from core.osint.query_parser import OSINTQueryParser


def _parse(query):
    return OSINTQueryParser().parse(query)


@pytest.mark.parametrize(("query", "numbers"), [
    ("phone:+493090120000, +49405550100", ["+493090120000", "+49405550100"]),
    ("phone:+49 30 90120000 +49 40 5550100", ["+49 30 90120000", "+49 40 5550100"]),
    ("phone:(030) 90120000; (040) 5550100", ["(030) 90120000", "(040) 5550100"]),
    ('phone:"+49 30 90120000", "040 5550100"', ["+49 30 90120000", "040 5550100"]),
    ("phone: 030/90120000", ["030/90120000"]),
    ("phone:030 90120000 ext 12", ["030 90120000 ext 12"]),
])
def test_phone_lists(query, numbers):
    parsed = _parse(query)
    assert (parsed.phone, parsed.phones, parsed.text) == (numbers[0], numbers, "")
    assert has_osint_operators(query)


@pytest.mark.parametrize(("query", "addresses", "text"), [
    ("ip:192.0.2.1", ["192.0.2.1"], ""),
    ("ip: 192.0.2.1 whois", ["192.0.2.1"], "whois"),
    ("ip:192.0.2.1:8080", ["192.0.2.1"], ""),
    ('ip:"192.0.2.1"', ["192.0.2.1"], ""),
    ("ip:192.0.2.1, 192.0.2.2", ["192.0.2.1", "192.0.2.2"], ""),
    ("ip:192.0.2.1, bitte prüfen", ["192.0.2.1"], ", bitte prüfen"),
    ("ip:2001:db8::1", ["2001:db8::1"], ""),
    ("ip: 2001:db8::1;::1", ["2001:db8::1", "::1"], ""),
    ("ip:[2001:db8::1]:443", ["2001:db8::1"], ""),
    ("ip:suspicious.ip.address", ["suspicious.ip.address"], ""),
])
def test_ip_values(query, addresses, text):
    parsed = _parse(query)
    assert (parsed.ip, parsed.ips, parsed.text) == (addresses[0], addresses, text)
    assert has_osint_operators(query)
    assert OSINTFlow._targets(parsed, "ip") == addresses
    assert OSINTFlow._osint_query_types(parsed) == ["general_osint"] * len(addresses)


@pytest.mark.parametrize(("query", "field", "value"), [
    ("username:@bob", "username", "bob"),
    ('username:"bob"', "username", "bob"),
    ("username: bob", "username", "bob"),
    ("username:bob, alice", "username", "bob"),
    ('domain:"x.example"', "domain", "x.example"),
    ("domain: x.example", "domain", "x.example"),
    ('email:"a@x.example"', "email", "a@x.example"),
    ("email:<a@x.example>.", "email", "a@x.example"),
])
def test_single_values(query, field, value):
    parsed = _parse(query)
    assert getattr(parsed, field) == value
    assert '"' not in parsed.text and ">" not in parsed.text
    assert has_osint_operators(query)


@pytest.mark.parametrize("query", [
    "IP: what is it?", "Domain: explained", "Username: how do I change it", "Phone: 2024 models", "zip: 192.0.2.1",
])
def test_prose_with_a_colon_is_no_operator(query):
    assert not has_osint_operators(query)


@pytest.mark.parametrize("command", ["remember", "forget"])
@pytest.mark.parametrize(("item", "value"), [
    ("phone:030 90120000", "030 90120000"),
    ("phone:+49 (0)30 90120000", "+49 (0)30 90120000"),
    ('phone:"040 5550100"', "040 5550100"),
    ('email:"a@x.example"', "a@x.example"),
    ("email:a@x.example", "a@x.example"),
    ('note:call "Bob" at 10:30', 'call "Bob" at 10:30'),
])
def test_memory_commands_keep_the_whole_value(command, item, value):
    parsed = _parse(f"{command} {item}")
    assert getattr(parsed, f"{command}_type") == item.partition(":")[0]
    assert getattr(parsed, f"{command}_value") == value


@pytest.mark.parametrize(("query", "field", "values", "text"), [
    ("domain:x.example, y.example", "domain", ["x.example", "y.example"], ""),
    ("domain:x.example, bitte prüfen", "domain", ["x.example"], "bitte prüfen"),
    ("domain:https://x.example/a?b=1", "domain", ["https://x.example/a?b=1"], ""),
    ("username:@bob, alice", "username", ["bob", "alice"], ""),
    ("username:bob;alice site:x.example", "username", ["bob", "alice"], ""),
    ("username:bob, please check", "username", ["bob"], "please check"),
])
def test_domain_and_username_lists(query, field, values, text):
    parsed = _parse(query)
    assert (getattr(parsed, field), getattr(parsed, f"{field}s"), parsed.text) == (values[0], values, text)
    assert OSINTFlow._targets(parsed, field) == values
    assert OSINTFlow._osint_query_types(parsed) == ["general_osint"] * len(values)


def test_osint_tool_reports_every_listed_ip(monkeypatch):
    from types import SimpleNamespace

    from core.osint.ip_intel import IPIntelligence
    from tools import osint_formatting
    from tools.osint_tool import OSINTTool

    tool = OSINTTool.__new__(OSINTTool)
    tool.ip_intel = SimpleNamespace(analyze=lambda ip: {"ip": ip})
    monkeypatch.setattr(tool, "_compliance_denial", lambda value, user_id, query_type: None)
    found = tool._collect_intelligence(_parse("ip:192.0.2.1, 192.0.2.2, 192.0.2.1"), "ip_intelligence", "u")
    assert found == {"ip": {"ip": "192.0.2.1"}, "ip_batch": [{"ip": "192.0.2.2"}]}

    monkeypatch.setattr(IPIntelligence, "format", lambda self, data: data["ip"])
    lines = osint_formatting._format_intelligence_sections({"intelligence": found})
    assert lines == ["192.0.2.1", "192.0.2.2"]
