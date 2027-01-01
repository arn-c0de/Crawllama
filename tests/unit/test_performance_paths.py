"""Work that must not be repeated or serialized: searches, parsing, scans and probes."""
import asyncio
import socket
import subprocess
import sys
import threading
import time
from types import SimpleNamespace
from unittest.mock import Mock, patch

import pytest
from ddgs.exceptions import DDGSException

import tools.page_reader as page_reader
import tools.web_search as web_search
import utils.text_cleaner as text_cleaner
import utils.validators as validators
from core.cache import CacheManager
from core.osint.company_intel import CompanyIntelligence
from core.osint.domain_intel import DomainIntelligence
from core.osint.social_intel import _MAX_PARALLEL_PLATFORMS, SocialIntelligence
from core.osint.sources.base import BreachResult, BreachSource
from core.osint.sources.manager import BreachManager
from tools.search_options import search_workers


def test_hits_after_a_refused_search_are_kept(monkeypatch):
    monkeypatch.setattr(web_search.time, "sleep", lambda _: None)
    search = Mock(side_effect=[DDGSException("No results found.")] * 2 + [[{"title": "hit"}]])
    assert web_search._ddgs_with_retry(search, "search") == [{"title": "hit"}]


def _public_address(*args):
    return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", 0))]


def test_stalled_dns_lookups_do_not_block_other_hosts(monkeypatch):
    release = threading.Event()

    def lookup(host, *args):
        if host.startswith("stalled"):
            release.wait(5)
        return _public_address()

    monkeypatch.setattr(validators.socket, "getaddrinfo", lookup)
    try:
        for index in range(5):  # their workers stay busy after the timeout
            assert validators._validate_hostname_ips(f"stalled{index}.example", "", dns_timeout=0.01)[0] is False
        assert validators._validate_hostname_ips("a.example", "", dns_timeout=1) == (True, None, "93.184.216.34")
    finally:
        release.set()


def test_dns_timeout_and_private_addresses_still_block(monkeypatch):
    release = threading.Event()
    monkeypatch.setattr(validators.socket, "getaddrinfo", lambda *args: release.wait(5))
    started = time.monotonic()
    try:
        safe, error, address = validators._validate_hostname_ips("a.example", "", dns_timeout=0.2)
    finally:
        release.set()
    assert (safe, address) == (False, None) and "timed out" in error
    assert time.monotonic() - started < 2

    private = [*_public_address(), (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("10.0.0.1", 0))]
    monkeypatch.setattr(validators.socket, "getaddrinfo", lambda *args: private)
    assert validators._validate_hostname_ips("a.example", "", dns_timeout=0.2)[0] is False


PAGE = """<html><body>
<nav><a href="/kontakt">Kontakt</a></nav>
<p>This paragraph is long enough to be kept. Mail info@example.com</p>
<a href="/a">A</a><a href="/a#top">A again</a><a href="http://[broken">bad</a><a href="/b">B</a>
</body></html>"""


def test_read_page_parses_once_and_keeps_navigation_links(monkeypatch):
    response = SimpleNamespace(text=PAGE, url="https://example.com/", headers={"Content-Type": "text/html"})
    fetched = []
    monkeypatch.setattr(page_reader, "_fetch_html_page", lambda url: response)
    monkeypatch.setattr(page_reader, "safe_get", lambda url, **kwargs: fetched.append(url))
    with patch.object(text_cleaner, "BeautifulSoup", wraps=text_cleaner.BeautifulSoup) as parser:
        # isinstance() needs the real class, so only count constructor calls
        monkeypatch.setattr(
            text_cleaner, "parse_html",
            lambda html: html if not isinstance(html, str) else parser(html, text_cleaner.HTML_PARSER),
        )
        monkeypatch.setattr(page_reader, "parse_html", text_cleaner.parse_html)
        text = page_reader.read_page("https://example.com/")
        assert parser.call_count == 1

    assert fetched == ["https://example.com/kontakt"]
    assert "This paragraph is long enough" in text
    assert "info@example.com" in text
    assert "Contact Subpages (1)" in text
    assert "Additional Subpages (2)" in text


def test_extract_links_skips_malformed_href_and_keeps_order():
    assert page_reader.extract_links(PAGE, "https://example.com/") == [
        "https://example.com/kontakt", "https://example.com/a", "https://example.com/b",
    ]


def _count_scans(cache, monkeypatch):
    scans = []
    original = cache._inventory
    monkeypatch.setattr(cache, "_inventory", lambda: scans.append(1) or original())
    return scans


def test_cache_writes_do_not_scan_the_directory_each_time(tmp_path, monkeypatch):
    cache = CacheManager(str(tmp_path))
    scans = _count_scans(cache, monkeypatch)
    for index in range(20):
        cache.set(f"key{index}", "value")
    assert len(scans) == 1


def test_cache_rescans_after_the_interval(tmp_path, monkeypatch):
    cache = CacheManager(str(tmp_path))
    cache.set("a", "value")
    scans = _count_scans(cache, monkeypatch)
    cache._scanned_at -= 3600
    cache.set("b", "value")
    assert len(scans) == 1


def test_cache_never_exceeds_its_quota_and_keeps_recent_entries(tmp_path):
    cache = CacheManager(str(tmp_path))
    cache.max_size_bytes = 5000
    for index in range(60):
        cache.set(f"key{index}", "x" * 300)
        assert sum(path.stat().st_size for path in tmp_path.glob("*.json")) <= 5000
    assert cache.get("key59") == "x" * 300
    assert cache.get("key0") is None


def test_cache_notices_growth_by_another_writer(tmp_path):
    cache, other = CacheManager(str(tmp_path)), CacheManager(str(tmp_path))
    cache.max_size_bytes = 5000
    cache.set("a", "x")
    for index in range(30):
        other.set(f"other{index}", "x" * 300)
    cache.set("b", "x" * 300)  # more than 5 % of the quota: due for a scan
    assert sum(path.stat().st_size for path in tmp_path.glob("*.json")) <= 5000


async def test_social_probes_run_in_parallel_but_never_twice_per_platform(monkeypatch):
    intel = SocialIntelligence()
    running, peak = [], []

    async def probe(username, platform):
        assert platform not in running
        running.append(platform)
        peak.append(len(running))
        await asyncio.sleep(0.005)
        running.remove(platform)
        return {"exists": platform in ("twitter", "linkedin"), "platform": platform, "username": username}

    monkeypatch.setattr(intel, "_probe_platform", probe)
    result = await intel.analyze_username("alice", ["unknown", *intel.platforms])

    assert 1 < max(peak) <= _MAX_PARALLEL_PLATFORMS
    assert [hit["platform"] for hit in result["platforms_found"]] == ["twitter", "linkedin"]
    assert result["platforms_not_found"] == [p for p in intel.platforms if p not in ("twitter", "linkedin")]

    # Ordered by template, then platform
    variations = await intel._check_username_variations("alice", ["twitter", "instagram", "linkedin"])
    assert [hit["platform"] for hit in variations[:2]] == ["twitter", "linkedin"]
    assert variations[0]["variation"] == variations[1]["variation"] != variations[2]["variation"]

    corporate = await intel._analyze_domain_social_presence("example.com")
    assert [(hit["username"], hit["platform"]) for hit in corporate["corporate_accounts"]] == [
        ("example", "twitter"), ("example", "linkedin"),
        ("officialexample", "twitter"), ("officialexample", "linkedin"),
    ]


def test_breach_sources_run_in_parallel_and_report_in_priority_order(monkeypatch):
    barrier = threading.Barrier(3, timeout=5)  # breaks unless all three run together

    class Source(BreachSource):
        rate_limit_delay = 0.0

        def __init__(self, name, delay, paste_count=0):
            super().__init__()
            self.name, self.delay, self.last_paste_count = name, delay, paste_count

        def query(self, email):
            barrier.wait()
            time.sleep(self.delay)
            if self.name == "broken":
                raise RuntimeError("down")
            return [BreachResult.email_hit("Shared", source="S", description=self.name)]

        def _query(self, email):
            raise AssertionError

    manager = BreachManager({"osint": {"breach_sources": {"slow": {"priority": 1}, "broken": {"priority": 2}}}})
    monkeypatch.setattr(manager, "_log_source_query", lambda *args: None)
    for source in (Source("fast", 0, 2), Source("broken", 0), Source("slow", 0.03)):
        manager.register_source(source)

    reply = manager.query_all("a@example.com")
    assert reply["sources_queried"] == ["slow", "broken", "fast"]
    assert reply["sources_failed"] == ["broken"]
    assert [hit["Description"] for hit in reply["breaches"]] == ["slow"]
    assert reply["paste_count"] == 2


def test_importing_the_cli_does_not_load_langchain():
    code = "import sys, main; sys.exit('langchain_core' in sys.modules)"
    assert subprocess.run([sys.executable, "-c", code], capture_output=True, timeout=50).returncode == 0


def _meeting(parties):
    """A call that only returns once *parties* calls run at the same time."""
    barrier = threading.Barrier(parties, timeout=5)
    return lambda *args, **kwargs: barrier.wait()


@pytest.mark.parametrize("key,workers", [("", 3), ("secret", 1)])
def test_searches_with_an_api_key_provider_stay_sequential(monkeypatch, key, workers):
    monkeypatch.setenv("BRAVE_API_KEY", key)
    monkeypatch.delenv("SERPER_API_KEY", raising=False)
    assert search_workers(("duckduckgo", "brave", "serper")) == workers
    assert search_workers(("duckduckgo",)) == 3


def test_company_discovery_runs_in_parallel_and_keeps_category_order(monkeypatch):
    monkeypatch.delenv("BRAVE_API_KEY", raising=False)
    monkeypatch.delenv("SERPER_API_KEY", raising=False)
    meet = _meeting(3)
    calls = []

    def search(query, **options):
        calls.append(query)
        if len(calls) <= 3:
            meet()
        return [{"title": f"Example Corp CEO {query}", "url": f"https://news.example/{len(query)}", "snippet": ""}]

    monkeypatch.setattr("core.osint.company_intel.search_with_fallback", search)
    categories, sources = CompanyIntelligence({})._run_discovery_searches(
        "Example Corp", [], {"providers": ("duckduckgo",)}
    )
    assert list(categories) == ["leadership", "structure", "risk", "profile", "business"]
    assert len(calls) == 5
    order = [source["category"] for source in sources]
    assert order == sorted(order, key=list(categories).index)


def test_domain_lookups_run_in_parallel_and_fill_their_own_fields(monkeypatch):
    intel = DomainIntelligence()
    meet = _meeting(4)
    for kind in ("mx", "txt", "ns", "cname"):
        monkeypatch.setattr(intel, f"_resolve_{kind}_records", lambda domain, kind=kind: meet() is None or [kind])
    results = {}
    intel._collect_dns_records(results, "example.com")
    assert results == {f"{kind}_records": [kind] for kind in ("mx", "txt", "ns", "cname")}

    pair = _meeting(2)
    monkeypatch.setattr(intel, "_reverse_dns_lookup", lambda ip: None if pair() is None or ip == "a" else ip)
    results = {"ips": ["a", "b"], "reverse_dns": []}
    intel._collect_reverse_dns(results)
    assert results["reverse_dns"] == ["b"]


def test_supplemental_domain_searches_keep_their_order(monkeypatch):
    meet = _meeting(2)

    def search(query, **kwargs):
        meet()
        return [{"title": query.text, "url": f"https://{query.text.split()[0][5:]}/", "snippet": ""}]

    monkeypatch.setattr(web_search, "web_search", search)
    monkeypatch.setattr(web_search, "rerank_results", lambda query, rows, **kwargs: rows)
    query = web_search._ResolvedQuery("x", "de-de", "general")
    rows = web_search._supplement_missing_domains([], ["a.example", "b.example"], query, 3, "moderate", 5)
    assert [row["url"] for row in rows] == ["https://a.example/", "https://b.example/"]


def test_dns_lookup_survives_a_lost_packet(monkeypatch):
    import dns.message
    import dns.query
    import dns.resolver
    import dns.rrset

    from core.osint import domain_intel, email_intel

    asked = []

    def udp(request, where, timeout=None, **kwargs):
        asked.append(timeout)
        if len(asked) % 2:
            raise dns.exception.Timeout(timeout=timeout)
        reply = dns.message.make_response(request)
        reply.answer.append(dns.rrset.from_text(request.question[0].name, 60, "IN", "MX", "10 mx.example.com."))
        return dns.message.from_wire(reply.to_wire())

    original_init = dns.resolver.Resolver.__init__

    def init(self, *args, **kwargs):
        original_init(self, configure=False)
        self.nameservers = ["192.0.2.53"]

    monkeypatch.setattr(dns.resolver.Resolver, "__init__", init)
    monkeypatch.setattr(dns.query, "udp", udp)
    assert email_intel.EmailIntelligence._query_mx("example.com") == ["10 mx.example.com"]
    assert domain_intel.DomainIntelligence()._resolve_mx_records("example.com") == ["10 mx.example.com."]
    assert len(asked) == 4
    assert max(asked) <= 2.0


def test_mail_servers_are_checked_in_parallel(monkeypatch):
    from core.osint import email_intel

    hosts = [f"10 mx{index}.example.com" for index in range(3)]
    barrier = threading.Barrier(len(hosts))

    def resolve(host):
        if host.startswith("mx"):
            barrier.wait(2)  # breaks unless all lookups run at the same time
        return ["93.184.216.34"]

    monkeypatch.setattr(email_intel, "resolve_public_addresses", resolve)
    monkeypatch.setattr(email_intel.EmailIntelligence, "_query_mx", staticmethod(lambda domain: hosts))
    assert email_intel.EmailIntelligence().check_mx_records("example.com") == hosts


def test_breach_index_finds_address_behind_similar_and_repeated_entries(tmp_path):
    import sqlite3

    from core.osint.sources.local_db_source import LocalDBBreachSource

    rows = [(f"user{index}.doe@x.com:pw", "similar.txt") for index in range(30)]
    rows += [(f"doe@x.com:pw{index}", "first.txt") for index in range(30)]
    rows += [("DOE@x.com;secret", "second.txt")]
    path = tmp_path / "index.db"
    connection = sqlite3.connect(path)
    connection.execute("CREATE VIRTUAL TABLE breaches USING fts5(raw, source)")
    connection.executemany("INSERT INTO breaches VALUES (?, ?)", rows)
    connection.commit()
    connection.close()

    source = LocalDBBreachSource()
    hits = source._query_sqlite(path, "doe@x.com")
    assert [hit.name for hit in hits] == ["first.txt", "second.txt"]
    assert "pw" not in str([hit.to_dict() for hit in hits])
    assert source.last_error is None


@pytest.mark.parametrize(("line", "found"), [
    ("Doe@X.com:pw", True), ("name,doe@x.com,pw", True), ("john.doe@x.com:pw", False),
    ("doe@x.com.au:pw", False), ("doe@x.community:pw", False), ("nothing", False),
])
def test_text_lists_match_the_whole_address(tmp_path, monkeypatch, line, found):
    from core.osint import email_vuln
    from core.osint.sources.local_db_source import LocalDBBreachSource

    (tmp_path / "list.txt").write_text(f"other@x.com:pw\n{line}\n", encoding="utf-8")
    monkeypatch.setattr(email_vuln, "BREACH_DIR", tmp_path)
    hits = LocalDBBreachSource()._scan_files(tmp_path, "doe@x.com")
    assert [hit.metadata["line"] for hit in hits] == ([2] if found else [])
    checker = email_vuln.EmailVulnerabilityIntel()
    public, answered = checker._check_public_lists("DOE@x.com")
    assert answered and [hit["line"] for hit in public] == ([2] if found else [])


@pytest.mark.parametrize(("phone", "region", "expected"), [
    ("+49 30 90120000", None, ["030 90120000", "+49 30 90120000", "+493090120000"]),
    ("0049 (30) 90120000", None, ["030 90120000", "+49 30 90120000", "+493090120000"]),
    ("030/90120000", "de", ["030 90120000", "+49 30 90120000", "+493090120000"]),
    ("06 4620 5002", "IT", ["06 4620 5002", "+39 06 4620 5002", "+390646205002"]),
    ("+1 212 555 0123", None, ["(212) 555-0123", "+1 212-555-0123", "+12125550123"]),
])
def test_phone_spellings_are_common_ones_in_fixed_order(phone, region, expected):
    pytest.importorskip("phonenumbers")
    from core.osint.phone_intel import PhoneIntelligence

    result = PhoneIntelligence().analyze_phone(phone, region)
    assert result["valid"]
    assert result["variations"][:3] == expected
    assert len(result["variations"]) == len(set(result["variations"]))


def test_unknown_phone_number_keeps_the_input_first():
    from core.osint.phone_intel import PhoneIntelligence

    assert PhoneIntelligence().generate_variations("+49 1")[:2] == ["+49 1", "+491"]


def test_contact_search_loads_distinct_pages_and_keeps_order(monkeypatch):
    phones = [f"+49 30 9012{index:04d}" for index in range(1, 9)]
    links = ["/#kontakt", "/about", "/about/", "/about#team", "/team", "/impressum", "/impressum/",
             "https://www.x.example/kontakt"]
    page = "".join(f"<a href='{link}'>x</a>" for link in links) + "".join(f"<p>Tel: {phone}</p>" for phone in phones)
    loaded = []

    def load(url, **kwargs):
        loaded.append(url)
        return SimpleNamespace(
            headers={"Content-Type": "text/html"}, url=url,
            text="<p>Info@x.example</p><p>info@x.example</p><p>+49-30-90120001</p><p>+49 40 5550100</p>",
        )

    monkeypatch.setattr(page_reader, "safe_get", load)
    found = page_reader.search_contact_info("https://x.example/", main_html=page)
    assert loaded == ["https://x.example/impressum", "https://www.x.example/kontakt", "https://x.example/about"]
    assert found["phones"] == [*phones, "+49 40 5550100"]
    assert found["emails"] == ["Info@x.example"]


@pytest.mark.parametrize(("kind", "value", "again"), [
    ("email", "a@x.example", "A@x.example"), ("phone", "+49 30 90120000", "030 90120000"),
    ("ip", "192.0.2.1", "192.0.2.1"), ("username", "bob", "bob"), ("domain", "x.example", "X.example"),
])
def test_repeated_scan_updates_the_stored_entry(tmp_path, kind, value, again):
    from core.memory.store import MemoryStore

    path = str(tmp_path / "memory.json")
    store = MemoryStore(path, per_user_limit=1)
    remember = getattr(store, f"remember_{kind}")
    assert remember(value, metadata={"scan": 1, "kept": True})
    assert remember(again, metadata={"scan": 2}) is False  # known, so no quota error either
    assert remember(again) is False
    entry, = MemoryStore(path).data[f"{kind}s"]
    assert entry["metadata"] == {"scan": 2, "kept": True}
    assert entry["last_updated"]
