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
