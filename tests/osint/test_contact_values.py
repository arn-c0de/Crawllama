"""Unusual but valid addresses, and the country of a phone number."""
import pytest

from core.osint.email_intel import EmailIntelligence
from core.osint.formatting import format_phone_intelligence
from core.osint.phone_intel import PhoneIntelligence
from core.osint.query_parser import OSINTQueryParser


@pytest.mark.parametrize(("value", "emails"), [
    ("o'neil@x.example", ["o'neil@x.example"]),
    ("a&b@x.example", ["a&b@x.example"]),
    ("max@müller.de, b@x.example", ["max@müller.de", "b@x.example"]),
    ("'max@x.example'", ["max@x.example"]),
    ("mailto:max@x.example", ["max@x.example"]),
    ('"Max M" <max@x.example>', ["max@x.example"]),
    ("max@x.example.", ["max@x.example"]),
    ("max@sub.x.co.uk b@x.example", ["max@sub.x.co.uk", "b@x.example"]),
])
def test_operator_never_looks_up_a_part_of_an_address(value, emails):
    assert OSINTQueryParser().parse(f"email:{value}").emails == emails


@pytest.mark.parametrize(("email", "valid"), [
    ("max@x.example", True), ("o'neil@x.example", True), ("max@müller.de", True), ("max+news@x.example", True),
    ("max..m@x.example", False), (".max@x.example", False), ("max@x", False), ("max@x..example", False),
    ("a b@x.example", False), ("a@b@x.example", False), ("max@x.example\n", False), ("x" * 65 + "@x.example", False),
])
def test_email_syntax(email, valid):
    assert EmailIntelligence().validate_syntax(email) is valid


def test_subdomains_of_disposable_providers():
    intel = EmailIntelligence()
    assert intel.is_disposable("sub.mailinator.com")
    assert not intel.is_disposable("notmailinator.com")


@pytest.mark.parametrize(("number", "country", "area"), [
    ("+49 30 90120000", "Germany", "Berlin"),
    ("+1 212 555 0123", "United States", "New York, NY"),
    ("+49 151 23456789", "Germany", None),
])
def test_country_is_not_the_city(number, country, area):
    pytest.importorskip("phonenumbers")
    result = PhoneIntelligence().analyze_phone(number)
    assert (result["country"], result["location"]) == (country, area)
    report = "\n".join(format_phone_intelligence(result))
    assert f"**Country:** {country}" in report
    assert ("**Area:**" in report) is (area is not None)
