"""Company history: archive lists, extraction, comparison and both operators. No network."""
import json
from datetime import date
from types import SimpleNamespace
from urllib.parse import parse_qs, urlsplit

import pytest

from core.agent.constants import has_osint_operators
from core.agent.osint_flow import OSINTFlow
from core.cache import CacheManager
from core.osint import company_history
from core.osint.archive_provider import ArchiveError, Snapshot, WaybackProvider, normalize_domain
from core.osint.company_history import CompanyHistoryIntelligence, _select, extract_page
from core.osint.query_parser import OSINTQueryParser

HEADER = ["timestamp", "original", "mimetype", "statuscode", "digest"]


def page(title, *, menu=("Shop", "Support"), body="", links=""):
    entries = "".join(f"<a href='/{item}'>{item}</a>" for item in menu)
    return f"<html><head><title>{title}</title></head><body><nav>{entries}</nav>{links}<p>{body}</p></body></html>"


class FakeFetcher:
    def __init__(self, text="", *, error=None, missing=False, content_type="text/html; charset=utf-8"):
        self.urls, self.text, self.error, self.missing = [], text, error, missing
        self.headers = {"Content-Type": content_type}

    def get(self, url, **_options):
        self.urls.append(url)
        if self.error:
            raise self.error
        return None if self.missing else SimpleNamespace(text=self.text, headers=self.headers, apparent_encoding="utf-8")


class FakeArchive:
    """Pages by (year, address); the home page has the address http://example.com/."""

    name = "fake"

    def __init__(self, pages):
        self.pages, self.requests = pages, []

    def list_snapshots(self, domain, from_year, to_year):
        self.requests.append("list")
        return [
            Snapshot(f"{year}0601000000", url) for year, url in sorted(self.pages)
            if url == "http://example.com/" and (from_year or 0) <= year <= (to_year or 9999)
        ]

    def fetch_snapshot(self, snapshot):
        self.requests.append(snapshot.raw_url)
        return self.pages.get((int(snapshot.timestamp[:4]), snapshot.original_url))

    def coverage(self, domain):
        return WaybackProvider(FakeFetcher(json.dumps([["timestamp"], ["20050101000000"], ["20050201000000"], ["20070101000000"]]))).coverage(domain)


@pytest.fixture(autouse=True)
def pauses(monkeypatch):
    waited = []
    monkeypatch.setattr(company_history.time, "sleep", waited.append)
    return waited


def history(pages, **options):
    return CompanyHistoryIntelligence({}, provider=FakeArchive(pages), live_fetcher=FakeFetcher(missing=True), **options)


def timeline(pages, **years):
    data = history(pages).analyze("Example", "example.com", **{"from_year": 2000, "to_year": 2020, **years})
    return [(event["kind"], event["category"], event["description"]) for event in data["timeline"]], data


HOME = "http://example.com/"

# ----- operators -----


def test_operators_are_parsed_and_routed():
    parsed = OSINTQueryParser().parse('company-history:"Example Corp" from:2015 to:2026 domain:example.com')
    assert (parsed.company_history, parsed.year_from, parsed.year_to, parsed.domain) == ("Example Corp", 2015, 2026, "example.com")
    assert not parsed.text
    assert OSINTQueryParser().parse("archive-coverage:example.com").archive_coverage == "example.com"
    assert has_osint_operators('company-history:"Example Corp"')
    assert has_osint_operators("archive-coverage:example.com")


def test_years_are_ordinary_words_in_other_queries():
    parsed = OSINTQueryParser().parse("site:example.com from:2015 to:2026")
    assert parsed.year_from is None and "from:2015" in parsed.text


# ----- archive -----


def test_list_skips_the_header_and_broken_rows():
    rows = [HEADER, ["20050102030405", HOME, "text/html", "200", "A"], ["bad"], ["2005", HOME, "text/html", "200", "B"], None]
    fetcher = FakeFetcher(json.dumps(rows))
    (snapshot,) = WaybackProvider(fetcher).list_snapshots("example.com", 2005, 2012)
    assert snapshot.date == "2005-01-02"
    assert snapshot.archive_url == f"https://web.archive.org/web/20050102030405/{HOME}"
    assert snapshot.raw_url == f"https://web.archive.org/web/20050102030405id_/{HOME}"
    url = urlsplit(fetcher.urls[0])
    query = parse_qs(url.query)
    assert url.hostname == "web.archive.org"
    assert (query["url"], query["from"], query["to"]) == (["example.com"], ["2005"], ["2012"])


@pytest.mark.parametrize("text", ["", "[]"])
def test_a_site_without_versions_is_no_error(text):
    provider = WaybackProvider(FakeFetcher(text))
    assert provider.list_snapshots("example.com") == []
    assert provider.coverage("example.com").total_snapshots == 0


@pytest.mark.parametrize("fetcher", [
    FakeFetcher(missing=True), FakeFetcher("<html>busy"), FakeFetcher('{"a": 1}'), FakeFetcher(error=ValueError("robots")),
])
def test_archive_failures_are_reported(fetcher):
    with pytest.raises(ArchiveError):
        WaybackProvider(fetcher).list_snapshots("example.com")
    result = CompanyHistoryIntelligence({}, provider=WaybackProvider(fetcher), live_fetcher=fetcher).analyze("x", "example.com")
    assert "Wayback Machine" in result["error"]


@pytest.mark.parametrize("fetcher", [FakeFetcher(missing=True), FakeFetcher(error=ValueError("robots"))])
@pytest.mark.parametrize("tor", [True, False])
def test_failures_name_tor_only_if_it_is_on(monkeypatch, fetcher, tor):
    monkeypatch.setattr("core.osint.archive_provider.is_tor_enabled", lambda: tor)
    with pytest.raises(ArchiveError) as caught:
        WaybackProvider(fetcher).coverage("example.com")
    assert ("Tor mode" in str(caught.value)) is tor
    assert "refused" not in str(caught.value)


def test_only_html_pages_are_read():
    snapshot = Snapshot("20050102030405", HOME)
    assert WaybackProvider(FakeFetcher("%PDF", content_type="application/pdf")).fetch_snapshot(snapshot) is None
    assert WaybackProvider(FakeFetcher(error=ValueError("too large"))).fetch_snapshot(snapshot) is None
    assert WaybackProvider(FakeFetcher("<p>hi")).fetch_snapshot(snapshot) == "<p>hi"


@pytest.mark.parametrize(("value", "expected"), [
    ("https://www.Example.com/about", "example.com"), ("müller.de", "xn--mller-kva.de"), ("Example Corp", ""),
    ("127.0.0.1", ""), ("localhost", ""), ("example.com&url=x", ""), ("", ""),
])
def test_domains_are_validated(value, expected):
    assert normalize_domain(value) == expected


# ----- comparison -----


def test_page_facts_are_extracted():
    facts = extract_page(page(
        "Example | Tools", body="CEO: Jane Doe. Registergericht HRB 12345, USt-ID DE123456789, info@example.com",
    ), "example.com")
    assert facts["title"] == "Example Tools"
    assert facts["leaders"] == ["CEO: Jane Doe"]
    assert facts["legal"] == ["HRB 12345", "VAT DE123456789"]
    assert facts["emails"] == ["info@example.com"]
    assert facts["menu"] == ["Shop", "Support"]


def test_changes_are_dated_and_facts_kept_apart_from_conclusions():
    events, data = timeline({
        (2005, HOME): page("Acme Tools", menu=("Shop", "Phones"), body="CEO: Jane Doe"),
        (2008, HOME): page("Zenith Cloud", menu=("Shop", "Hosting"), body="CEO: John Smith"),
        (2009, HOME): page("Zenith Cloud", menu=("Shop", "Hosting"), body="CEO: John Smith"),
    })
    assert ("verified", "website", 'Page title changed from "Acme Tools" to "Zenith Cloud"') in events
    assert ("verified", "product", "Menu entries no longer shown: Phones") in events
    assert ("verified", "product", "Menu entries new: Hosting") in events
    assert ("inferred", "leadership", "Possible change of CEO: Jane Doe followed by John Smith") in events
    assert [kind for kind, category, _ in events if category == "rebrand"] == ["inferred"]
    event = data["timeline"][0]
    assert (event["after"], event["date"]) == ("2005-06-01", "2008-06-01")
    assert all(source.startswith("https://web.archive.org/web/") for source in event["sources"])

    report = CompanyHistoryIntelligence.format_report(data)
    verified, inferred = report.split("### Inferred Changes")
    assert "Page title changed" in verified and "Possible" not in verified
    assert "Possible rebranding" in inferred


def test_a_confirmed_change_is_more_certain():
    def confidence(last):
        _, data = timeline({(2005, HOME): page("Acme One"), (2006, HOME): page("Acme Two"), (2007, HOME): page(last)})
        return data["timeline"][0]["confidence"]

    assert confidence("Acme Two") > confidence("Acme One")


def test_a_missing_imprint_is_no_change():
    link = "<a href='/imprint'>Imprint</a>"
    imprint = page("Imprint", menu=(), body="HRB 12345, Managing director: Jane Doe")
    events, _ = timeline({
        (2005, HOME): page("Acme", links=link), (2005, HOME + "imprint"): imprint,
        (2006, HOME): page("Acme", links=link),
        (2007, HOME): page("Acme", links=link), (2007, HOME + "imprint"): imprint,
    })
    assert events == []


def test_imprint_changes_are_found():
    link = "<a href='/imprint'>Imprint</a>"
    events, _ = timeline({
        (2005, HOME): page("Acme", links=link), (2005, HOME + "imprint"): page("Imprint", menu=(), body="HRB 12345"),
        (2006, HOME): page("Acme", links=link), (2006, HOME + "imprint"): page("Imprint", menu=(), body="HRB 99999"),
    })
    assert ("verified", "legal", "Register and VAT numbers new: HRB 99999") in events


def test_links_to_other_hosts_are_not_followed():
    intel = history({(2005, HOME): page("Acme", links="<a href='http://10.0.0.1/imprint'>Imprint</a><a href='file:///about'>About</a>")})
    intel.analyze("Example", "example.com", to_year=2005)
    assert [request for request in intel.provider.requests if request != "list"] == [f"https://web.archive.org/web/20050601000000id_/{HOME}"]


def test_page_text_cannot_add_markup_to_the_report():
    _, data = timeline({(2005, HOME): page("Acme"), (2006, HOME): page("Acme ](http://evil.test) &lt;img src=x&gt; `**x**`")})
    report = CompanyHistoryIntelligence.format_report(data)
    assert "](http://evil.test)" not in report and "<img" not in report and "**x**" not in report


# ----- limits, cache and messages -----


def test_versions_are_spread_over_the_whole_time():
    snapshots = [Snapshot(f"{year}0101000000", HOME) for year in range(1997, 2027)]
    chosen = _select(snapshots, 12)
    assert len(chosen) == len(set(chosen)) == 12
    assert (chosen[0], chosen[-1]) == (snapshots[0], snapshots[-1])


def test_a_repeated_query_asks_the_archive_nothing(tmp_path):
    intel = history({(2005, HOME): page("Acme One"), (2006, HOME): page("Acme Two")}, cache=CacheManager(str(tmp_path)))
    first = intel.analyze("Example", "example.com", 2005, 2006)
    asked = len(intel.provider.requests)
    assert intel.analyze("Example", "example.com", 2005, 2006) == first
    assert len(intel.provider.requests) == asked
    assert intel.list_coverage("Example", "example.com") == intel.list_coverage("Example", "example.com")
    assert all("<html" not in path.read_text() for path in tmp_path.glob("*.json"))


def test_failed_versions_are_tried_once_more_in_order(pauses):
    intel = history({(year, HOME): page(f"Acme {year}") for year in (2005, 2006, 2007)})
    fetch, failures = intel.provider.fetch_snapshot, [None]

    def flaky(snapshot):
        return failures.pop() if snapshot.timestamp.startswith("2006") and failures else fetch(snapshot)

    intel.provider.fetch_snapshot = flaky
    data = intel.analyze("Example", "example.com", 2005, 2007)
    assert [version["date"][:4] for version in data["versions"]] == ["2005", "2006", "2007"]
    assert data["skipped"] == 0 and len(pauses) == 1


def test_menus_before_html5_are_found():
    html = "<title>x</title><ul id='main-nav'><li><a href='/p'>Products</a></ul><div class='topmenu'><a href='/s'>Support</a></div><p class='navy'><a href='/o'>Other</a></p>"
    assert extract_page(html, "example.com")["menu"] == ["Products", "Support"]


def test_the_time_limit_is_reported(monkeypatch):
    monkeypatch.setattr(company_history, "_MAX_RUN_SECONDS", 0)
    _, data = timeline({(2005, HOME): page("A"), (2006, HOME): page("B")})
    assert data["skipped"] == 2 and "could not be loaded" in CompanyHistoryIntelligence.format_report(data)


@pytest.mark.parametrize("years", [(1990, None), (None, date.today().year + 1), (2012, 2005)])
def test_impossible_years_are_refused(years):
    intel = history({})
    assert intel.analyze("Example", "example.com", *years)["error"]
    assert intel.provider.requests == []


def test_the_live_page_is_the_last_version():
    intel = CompanyHistoryIntelligence(
        {}, provider=FakeArchive({(2005, HOME): page("Acme One")}), live_fetcher=FakeFetcher(page("Acme Now")),
    )
    data = intel.analyze("Example", "example.com")
    assert data["versions"][-1] == {"date": date.today().isoformat(), "url": "https://example.com/"}
    assert data["timeline"][0]["description"].endswith('to "Acme Now"')


def test_the_website_is_searched_by_name(monkeypatch):
    monkeypatch.setattr("core.osint.company_intel.search_with_fallback", lambda *_a, **_k: [
        {"url": "https://en.wikipedia.org/wiki/Acme", "title": "Acme"}, {"url": "https://www.acme.com/", "title": "Acme"},
    ])
    assert history({}).resolve_domain("Acme Inc") == "acme.com"
    monkeypatch.setattr("core.osint.company_intel.search_with_fallback", lambda *_a, **_k: [])
    assert "domain:example.com" in history({}).analyze("Acme Inc")["error"]


def test_coverage_counts_days_by_year():
    data = history({}).list_coverage("Example", "example.com")
    assert data["years"] == {2005: 2, 2007: 1}
    report = CompanyHistoryIntelligence.format_coverage(data)
    assert "| 2005 | 2 |" in report and "2007-01-01" in report


# ----- agent -----


@pytest.fixture
def flow(monkeypatch):
    compliance = SimpleNamespace(
        check_query=lambda *_a: (True, ""), rate_limits={},
        get_usage_stats=lambda _user: {
            "total_requests_last_hour": 1, "remaining_limits": dict.fromkeys(("email_search", "phone_search", "general_osint"), 9),
        },
    )
    monkeypatch.setattr(OSINTFlow, "_init_compliance", lambda *_a: compliance)
    flow = OSINTFlow(SimpleNamespace(config={}, cache=None, enable_web=True))
    intel = history({(2005, HOME): page("Acme One"), (2006, HOME): page("Acme Two")})
    monkeypatch.setattr(flow, "_history_component", lambda: intel)
    flow.compliance = compliance
    return flow


def test_the_agent_answers_both_operators(flow):
    answer = flow.handle_osint_query('company-history:"Example" domain:example.com from:2005 to:2006')
    assert answer.startswith("## Company History") and "Acme Two" in answer and "Usage Stats" in answer
    assert flow.handle_osint_query("archive-coverage:example.com").startswith("## Archive Coverage")


def test_the_api_lookup_respects_the_same_rules(flow):
    data = flow.company_history("Example", "example.com", from_year=2005, to_year=2006)
    assert data["timeline"] and data["report"].startswith("## Company History")
    assert flow.company_history("Example", "example.com", coverage=True)["total_snapshots"] == 3
    flow.compliance.check_query = lambda *_a: (False, "limit reached")
    assert "limit reached" in flow.company_history("Example", "example.com")["error"]
    flow.agent.enable_web = False
    assert "disabled" in flow.company_history("Example", "example.com")["error"]
    flow.agent.enable_web, flow.agent.config = True, {"osint": {"enabled": False}}
    assert "disabled" in flow.company_history("Example", "example.com")["error"]
