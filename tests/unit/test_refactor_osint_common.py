"""Tests for the shared OSINT helpers in core.osint._common."""

import math

import pytest

from core.osint._common import EMAIL_SYNTAX_RE, classify_severity
from core.osint.email_intel import EmailIntelligence
from core.osint.email_vuln import EmailVulnerabilityIntel
from core.osint.query_parser import SearchQuery

LADDER = (((0, 0), 'none'), ((2, 1), 'low'), ((10, math.inf), 'high'))


@pytest.mark.parametrize(
    ("counts", "expected"),
    [((0, 0), 'none'), ((2, 1), 'low'), ((2, 2), 'high'), ((10, 99), 'high'), ((11, 0), 'critical')],
)
def test_classify_severity_picks_first_matching_rung(counts, expected):
    assert classify_severity(counts, LADDER) == expected


def test_classify_severity_default_and_length_mismatch():
    assert classify_severity((5,), (((1,), 'low'),), default='max') == 'max'
    with pytest.raises(ValueError):
        classify_severity((1, 2), (((1,), 'low'),))


@pytest.mark.parametrize(
    ("email", "valid"),
    [("test@example.com", True), ("a.b+c@sub.example.co", True), ("invalid.email", False), ("a@b", False), ("a b@c.de", False)],
)
def test_email_syntax_re(email, valid):
    assert bool(EMAIL_SYNTAX_RE.match(email)) is valid


@pytest.mark.parametrize(
    ("breaches", "pastes", "expected"),
    [(0, 0, 'none'), (0, 1, 'low'), (2, 1, 'low'), (2, 2, 'medium'), (5, 3, 'medium'),
     (5, 4, 'high'), (10, 50, 'high'), (11, 0, 'critical')],
)
def test_breach_severity_ladder(breaches, pastes, expected):
    intel = EmailIntelligence()
    assert intel._calculate_breach_severity({'breach_count': breaches, 'paste_count': pastes}) == expected
    assert intel._calculate_breach_severity(
        {'breach_count': breaches, 'paste_count': pastes, 'inconclusive': True}
    ) == 'unknown'


@pytest.mark.parametrize(
    ("leaks", "expected"),
    [(0, 'none'), (1, 'low'), (2, 'medium'), (3, 'medium'), (4, 'high'), (5, 'high'), (6, 'critical')],
)
def test_vulnerability_severity_ladder(leaks, expected):
    assert EmailVulnerabilityIntel()._calculate_vulnerability_severity({'leak_count': leaks}) == expected


def test_search_query_repr_quotes_free_text_fields_only():
    query = SearchQuery(text="t", site="a.com", intext="x y", phone="+49 1", exclude=["b"], raw_query="ignored")
    assert repr(query) == "SearchQuery(text='t', site=a.com, intext='x y', phone='+49 1', exclude=['b'])"
