"""OSINT report sections and memory intel of the agent: failures, fallbacks, privacy."""
from types import SimpleNamespace

import pytest

from core.memory.store import MemoryStore, use_memory_store
from utils.content_sanitizer import EXTERNAL_CONTENT_END, EXTERNAL_CONTENT_START

EMAIL = "jane@corp.example"
LONG_DESCRIPTION = "x" * 200


def _sources(breaches=(), failed=(), queried=("hibp", "leakcheck")):
    return {"breaches": list(breaches), "sources_queried": list(queried), "sources_failed": list(failed)}


ADOBE = {"Name": "Adobe", "BreachDate": "2013-10-04", "Source": "HIBP", "Description": LONG_DESCRIPTION}


@pytest.fixture
def store(tmp_path, monkeypatch):
    """An empty memory store that the flows under test resolve."""
    monkeypatch.chdir(tmp_path)  # no local breach lists
    memory = MemoryStore(str(tmp_path / "memory.json"))
    with use_memory_store(lambda: memory):
        yield memory


@pytest.fixture
def email_sources(monkeypatch):
    """Replace the network lookups of the email report; returns the knobs."""
    knobs = SimpleNamespace(profiles={}, breaches=_sources(), social_error=None)

    async def discover(self, email):
        if knobs.social_error:
            raise knobs.social_error
        return knobs.profiles

    monkeypatch.setattr("core.osint.social_intel.SocialIntelligence.discover_profiles_by_email", discover)
    monkeypatch.setattr("core.agent.osint_email_flow._query_breach_sources", lambda email: knobs.breaches)
    return knobs


def _valid_email_intel(valid=True):
    result = {
        "email": EMAIL, "valid": valid, "domain": "corp.example", "username": "jane",
        "disposable": False, "domain_exists": True, "confidence": 0.9,
    }
    return SimpleNamespace(analyze_email=lambda email, include_breaches: result)


# --- email -----------------------------------------------------------------

def test_email_report_survives_a_crashing_analyzer(make_agent, store, email_sources):
    def crash(email, include_breaches):
        raise RuntimeError("dns down")

    lines = make_agent().osint_flow._process_email_intelligence(EMAIL, SimpleNamespace(analyze_email=crash))
    assert lines == ["⚠️ Email analysis failed."]


def test_invalid_email_is_not_sent_to_breach_or_platform_lookups(make_agent, store, email_sources):
    email_sources.social_error = AssertionError("an invalid address must not be looked up")
    report = "\n".join(make_agent().osint_flow._process_email_intelligence(EMAIL, _valid_email_intel(valid=False)))
    assert "**Valid:** ✗ False" in report
    assert "Platform & Breach Analysis" not in report and "Error" not in report
    assert store.get_all_emails() == []


def test_compromised_email_report_lists_breach_platform_and_stores_the_result(make_agent, store, email_sources):
    email_sources.breaches = _sources([ADOBE])
    email_sources.profiles = {"username_matches": [
        {"platform": "github", "url": "https://github.com/jane", "profile_data": {"display_name": "Jane D."}},
    ]}
    report = "\n".join(make_agent().osint_flow._process_email_intelligence(EMAIL, _valid_email_intel()))

    assert "**Status:** COMPROMISED" in report and "**Breach Count:** 1" in report
    assert "1. **Adobe** (2013-10-04)" in report
    assert "x" * 150 + "..." in report and "x" * 151 not in report  # long descriptions are cut
    assert "✓ **Github**" in report and "Name: Jane D." in report and "URL: https://github.com/jane" in report
    assert "Platforms found: 1" in report and "Breach status: ⚠️ COMPROMISED" in report
    assert "CLEAN" not in report and "Limited online presence" not in report
    # the leak section shows the MD5 but only a prefix of the SHA1
    assert "**Found in:** HIBP" in report and "1. HIBP (breach)" in report
    sha1_line = next(line for line in report.splitlines() if "SHA1:" in line)
    assert sha1_line.endswith("...") and len(sha1_line.split()[-1]) == 19

    summary = store.get_email_with_breach_info(EMAIL)["breach_summary"]
    assert summary["status"] == "COMPROMISED"
    assert summary["details"][0]["breach_count"] == 1


def test_clean_email_is_reported_clean_only_when_every_source_answered(make_agent, store, email_sources):
    flow = make_agent().osint_flow
    report = "\n".join(flow._search_email_online(EMAIL))
    assert "**✅ Breach Status:** CLEAN" in report and "NOT FOUND IN PUBLIC LISTS" in report
    assert "good privacy practices" in report
    assert store.get_email_with_breach_info(EMAIL)["breach_summary"]["status"] == "SAFE"


def test_unreachable_breach_manager_reports_unknown_not_clean(make_agent, store, monkeypatch):
    async def no_profiles(self, email):
        return {}

    def broken_manager():
        raise OSError("no keyring")

    monkeypatch.setattr("core.osint.social_intel.SocialIntelligence.discover_profiles_by_email", no_profiles)
    monkeypatch.setattr("core.osint.sources.create_default_manager", broken_manager)

    report = "\n".join(make_agent().osint_flow._search_email_online(EMAIL))
    assert "**❔ Breach Status:** UNKNOWN" in report and "**❔ Vulnerability Status:** UNKNOWN" in report
    assert "NOT a clean result" in report
    assert "✅" not in report and "good privacy practices" not in report
    assert "exposure is unknown" in report
    assert store.get_email_with_breach_info(EMAIL)["breach_summary"]["status"] == "UNKNOWN"


def test_failed_platform_lookup_keeps_the_breach_result_and_leaks_nothing(make_agent, store, email_sources, caplog):
    email_sources.social_error = RuntimeError(f"GET https://api.example/v1/{EMAIL}?key=s3cret failed")
    email_sources.breaches = _sources([ADOBE])
    report = "\n".join(make_agent().osint_flow._search_email_online(EMAIL))
    # the breach check is independent of the platform lookup and still reported
    assert "**Status:** COMPROMISED" in report and "Breach status: ⚠️ COMPROMISED" in report
    assert "**❔ Social Platforms:** UNKNOWN" in report and "Platforms found: ❔ UNKNOWN" in report
    assert "Could not complete analysis" not in report
    assert EMAIL not in report and "s3cret" not in report
    assert EMAIL not in caplog.text and "s3cret" not in caplog.text
    assert store.get_email_with_breach_info(EMAIL)["breach_summary"]["status"] == "COMPROMISED"


def test_failed_platform_lookup_is_not_reported_as_limited_presence(make_agent, store, email_sources):
    email_sources.social_error = OSError("offline")
    report = "\n".join(make_agent().osint_flow._search_email_online(EMAIL))
    assert "**✅ Breach Status:** CLEAN" in report
    assert "Limited online presence" not in report and "good privacy practices" not in report


def test_breach_check_error_does_not_leak_the_address_into_the_report(make_agent, store, email_sources, monkeypatch):
    def broken(self, email, manager_results):
        raise RuntimeError(f"GET https://api.example/v1/{EMAIL}?key=s3cret failed")

    monkeypatch.setattr("core.osint.email_intel.EmailIntelligence.check_data_breaches", broken)
    lines = make_agent().osint_flow._search_email_online(EMAIL)
    report = "\n".join(lines)
    assert lines[-1].startswith("**Error:** Could not complete analysis")
    assert EMAIL not in report and "s3cret" not in report
    assert "CLEAN" not in report


def test_failed_memory_write_does_not_lose_the_email_report(make_agent, email_sources, tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)

    def no_store():
        raise OSError("disk full")

    email_sources.breaches = _sources([ADOBE])
    with use_memory_store(no_store):
        report = "\n".join(make_agent().osint_flow._search_email_online(EMAIL))
    assert "**Status:** COMPROMISED" in report and "Error" not in report


# --- phone -----------------------------------------------------------------

PHONE = {
    "input": "030 90120000", "valid": True, "formatted": "+49 30 90120000", "country": "Germany",
    "type": "fixed_line", "carrier": "Telekom", "confidence": 0.8,
    "variations": ["030 90120000", "+49 30 90120000", "+493090120000", "03090120000"],
}


def _phone_intel(result):
    return SimpleNamespace(analyze_phone=lambda phone: result)


@pytest.mark.parametrize("result", [None, "n/a", RuntimeError("parser crashed")])
def test_phone_report_survives_a_failed_analysis(make_agent, monkeypatch, result):
    def analyze(phone):
        if isinstance(result, Exception):
            raise result
        return result

    monkeypatch.setattr("tools.web_search.web_search", lambda *a, **k: pytest.fail("no search without a number"))
    lines = make_agent().osint_flow._process_phone_intelligence("030", SimpleNamespace(analyze_phone=analyze))
    assert lines == ["⚠️ Phone analysis failed."]


def test_invalid_phone_is_neither_searched_nor_given_suggestions(make_agent, monkeypatch):
    monkeypatch.setattr("tools.web_search.web_search", lambda *a, **k: pytest.fail("invalid number was searched"))
    report = "\n".join(make_agent().osint_flow._process_phone_intelligence(
        "12", _phone_intel({"input": "12", "valid": False})
    ))
    assert "**Valid:** ✗ False" in report
    assert "AI Analysis" not in report and "Online Search Results" not in report


def test_valid_phone_report_has_suggestions_and_deduplicated_mentions(make_agent, monkeypatch):
    searched = []

    def web_search(query, **options):
        searched.append(query)
        return [
            {"title": "Directory", "url": "https://dir.example/1", "snippet": "s" * 300},
            {"url": f"https://other.example/{len(searched)}"},
        ]

    monkeypatch.setattr("tools.web_search.web_search", web_search)
    agent = make_agent()
    report = "\n".join(agent.osint_flow._process_phone_intelligence(PHONE["input"], _phone_intel(PHONE)))

    assert "• Germany landline +49 30 90120000" in report
    assert "• Telekom +49 30 90120000" in report
    # the first variation that is neither the input nor the formatted number
    assert '• "+493090120000" contact' in report
    # only the first three variations are searched, each as an exact phrase
    assert sorted(searched) == sorted(f'"{v}"' for v in PHONE["variations"][:3])
    assert "**Found 4 mentions online:**" in report  # the shared hit counts once
    assert "**No Title**" in report
    assert "s" * 250 + "..." in report and "s" * 251 not in report
    assert agent.session.last_search_query == "phone:030 90120000"
    assert len(agent.session.last_search_results) == 4


def test_phone_number_is_never_sent_to_a_fallback_search_provider(make_agent, monkeypatch):
    monkeypatch.setattr("tools.web_search.web_search", lambda *a, **k: pytest.fail("number left for a third party"))
    agent = make_agent()
    agent.config["search"] = {"provider": "brave", "fallback_providers": ["serper"]}
    agent.session.set_search_results([{"title": "kept", "url": "https://kept.example"}], "old")

    assert agent.osint_flow._search_phone_online(PHONE) == []
    assert agent.session.last_search_query == "old"


def test_phone_without_mentions_says_so_and_tolerates_search_errors(make_agent, monkeypatch):
    def web_search(query, **options):
        raise TimeoutError("search engine refused")

    monkeypatch.setattr("tools.web_search.web_search", web_search)
    report = "\n".join(make_agent().osint_flow._search_phone_online(PHONE))
    assert "**No public mentions found.**" in report and "Found" not in report


@pytest.mark.parametrize("line_type,label", [
    ("mobile", "mobile"), ("voip", "VoIP number"), ("pager", "phone number"),
])
def test_phone_suggestions_name_the_line_type(make_agent, line_type, label):
    queries = make_agent().osint_flow._generate_phone_ai_suggestions(
        {"country": "Germany", "type": line_type, "formatted": "+49 151 1", "input": "+49 151 1"}
    )
    assert queries == [f"Germany {label} +49 151 1"]


# --- domain / IP / username --------------------------------------------------

def _domain_intel(result, formatter=lambda result: "FORMATTED"):
    return SimpleNamespace(analyze_domain=lambda domain: result, format_results=formatter)


def _raise(error):
    def call(*args, **kwargs):
        raise error
    return call


def test_domain_report_survives_a_crashing_analyzer(make_agent, store):
    agent = make_agent()
    intel = SimpleNamespace(analyze_domain=_raise(RuntimeError("whois down")), format_results=str)
    assert agent.osint_flow._process_domain_intelligence("corp.example", intel) == ["⚠️ Domain analysis failed."]
    assert store.get_all_domains() == []


def test_domain_report_falls_back_when_the_formatter_fails(make_agent, store):
    result = {
        "domain": "https://corp.example/about", "valid": True, "ips": ["192.0.2.1", "192.0.2.2", "192.0.2.3", "192.0.2.4"],
        "geolocation": {"city": "Berlin", "country": "Germany"}, "confidence": 0.75,
    }
    agent = make_agent()
    report = "\n".join(agent.osint_flow._process_domain_intelligence(
        "corp.example", _domain_intel(result, _raise(KeyError("whois")))
    ))

    assert "**Valid:** ✓ True" in report
    assert "**IPs:** 192.0.2.1, 192.0.2.2, 192.0.2.3" in report and "192.0.2.4" not in report
    assert "**Location:** Berlin, Germany" in report and "**Confidence:** 0.75" in report
    assert agent.session.last_search_query == "domain:corp.example"
    # stored without scheme and path
    (entry,) = store.get_all_domains()
    assert entry["value"] == "corp.example"
    assert entry["metadata"]["confidence"] == 0.75


def test_invalid_domain_is_reported_but_not_remembered(make_agent, store):
    report = "\n".join(make_agent().osint_flow._process_domain_intelligence(
        "nope.invalid", _domain_intel({"domain": "nope.invalid", "valid": False}, lambda result: "")
    ))
    assert "**Domain:** nope.invalid" in report and "**Valid:** ✗ False" in report
    assert "Confidence" not in report
    assert store.get_all_domains() == []


def test_failed_dns_lookup_keeps_the_addresses_of_an_earlier_domain_scan(make_agent, store):
    flow = make_agent().osint_flow
    flow._process_domain_intelligence("corp.example", _domain_intel(
        {"domain": "corp.example", "valid": True, "ips": ["192.0.2.1"], "confidence": 0.9}
    ))
    flow._process_domain_intelligence("corp.example", _domain_intel(
        {"domain": "corp.example", "valid": True, "ips": [], "confidence": 0.1}
    ))
    (entry,) = store.get_all_domains()
    assert entry["metadata"]["ips"] == ["192.0.2.1"] and entry["metadata"]["confidence"] == 0.9


def _ip_intel(result, formatter=lambda result: "FORMATTED"):
    async def lookup_ip(ip):
        if isinstance(result, Exception):
            raise result
        return result

    return SimpleNamespace(lookup_ip=lookup_ip, format_results=formatter)


def test_ip_report_survives_a_failed_lookup(make_agent, store):
    agent = make_agent()
    lines = agent.osint_flow._process_ip_intelligence("192.0.2.7", _ip_intel(ConnectionError("offline")))
    assert lines == ["⚠️ IP analysis failed."]
    assert store.get_all_ips() == [] and agent.session.last_search_query != "ip:192.0.2.7"


def test_ip_report_falls_back_when_the_formatter_fails(make_agent, store):
    result = {
        "ip": "192.0.2.7", "valid": True, "type": "IPv4", "confidence_score": 0.5,
        "geolocation": {"city": "Hamburg", "country": "Germany", "isp": "Example Net"},
    }
    report = "\n".join(make_agent().osint_flow._process_ip_intelligence(
        "192.0.2.7", _ip_intel(result, _raise(TypeError("bad field")))
    ))
    assert "**IP:** 192.0.2.7" in report and "**Type:** IPv4" in report
    assert "**Location:** Hamburg, Germany" in report and "**ISP:** Example Net" in report
    assert "**Confidence:** 0.50" in report
    (entry,) = store.get_all_ips()
    assert entry["value"] == "192.0.2.7" and entry["metadata"]["confidence"] == 0.5


def _social_intel(result):
    async def analyze_username(username):
        if isinstance(result, Exception):
            raise result
        return result

    return SimpleNamespace(analyze_username=analyze_username)


def test_username_report_survives_failed_and_empty_lookups(make_agent, store):
    flow = make_agent().osint_flow
    assert flow._process_username_intelligence("jane", _social_intel(TimeoutError())) == [
        "⚠️ Username analysis failed."
    ]
    assert flow._process_username_intelligence("jane", _social_intel({})) == ["⚠️ No username data found."]
    assert store.get_all_usernames() == []


def test_username_without_hits_is_not_called_absent_when_platforms_did_not_answer(make_agent, store):
    flow = make_agent().osint_flow
    incomplete = "\n".join(flow._process_username_intelligence("jane", _social_intel({
        "username": "jane", "platforms_found": [], "platforms_unchecked": ["reddit", "github"],
        "summary": {"total_platforms_checked": 3, "confidence_score": 0},
    })))
    assert "0 (incomplete, see below)" in incomplete and "not found on any platform" not in incomplete
    assert "No answer from:** reddit, github" in incomplete

    absent = "\n".join(flow._process_username_intelligence("jane", _social_intel({
        "username": "jane", "platforms_found": [], "summary": {"total_platforms_checked": 5},
    })))
    assert "0 (username not found on any platform)" in absent and "No answer from" not in absent
    assert "**Total platforms checked:** 5" in absent
    assert store.get_all_usernames() == []  # nothing found: nothing remembered


def test_username_hit_on_a_platform_that_did_not_answer_this_time_is_kept(make_agent, store):
    flow = make_agent().osint_flow

    def scan(found, unchecked=()):
        return "\n".join(flow._process_username_intelligence("jane", _social_intel({
            "username": "jane",
            "platforms_found": [{"platform": name, "url": f"https://{name}.example/jane"} for name in found],
            "platforms_unchecked": list(unchecked),
            "summary": {"total_platforms_checked": 4, "confidence_score": 50},
        })))

    first = scan(["github", "reddit"])
    assert "**Platforms found:** 2" in first and "URL: https://github.example/jane" in first
    assert "**Presence:** 50% of checked platforms" in first

    scan(["github"], unchecked=["reddit"])
    (entry,) = store.get_all_usernames()
    assert entry["metadata"]["platforms"] == ["github", "reddit"]
    assert entry["metadata"]["confidence"] == 0.5

    scan(["github"])  # reddit answered: the account is gone
    (entry,) = store.get_all_usernames()
    assert entry["metadata"]["platforms"] == ["github"]


# --- memory intel ------------------------------------------------------------

def test_auto_store_takes_values_from_the_query_only(make_agent, store):
    agent = make_agent()
    agent.session.conversation_history.append({"query": "q", "response": "Contact: old@corp.example"})
    agent.intel_flow.auto_store_intel(f"merke dir {EMAIL} und +49 30 90120000")
    assert [e["value"] for e in store.get_all_emails()] == [EMAIL]
    assert len(store.get_all_phones()) == 1
    assert store.get_all_notes() == []


def test_auto_store_from_the_previous_answer_with_urls_as_notes(make_agent, store):
    agent = make_agent()
    agent.session.conversation_history.append({
        "query": "kontakt?",
        "response": "Mail a@corp.example, b@corp.example, Tel. 04321/99 00 000, see https://corp.example/imprint",
    })
    agent.intel_flow.auto_store_intel("merke dir alle emails als Notiz")
    assert [e["value"] for e in store.get_all_emails()] == ["a@corp.example", "b@corp.example"]
    assert len(store.get_all_phones()) == 1
    assert [n["text"] for n in store.get_all_notes()] == ["URL: https://corp.example/imprint"]
    assert store.get_all_emails()[0]["metadata"]["source"] == "context"


def test_auto_store_without_a_notes_word_keeps_urls_out_of_the_notes(make_agent, store):
    agent = make_agent()
    agent.session.conversation_history.append({"query": "q", "response": "a@corp.example https://corp.example"})
    agent.intel_flow.auto_store_intel("remember those")
    assert len(store.get_all_emails()) == 1 and store.get_all_notes() == []


def test_auto_store_continues_after_the_quota_rejects_one_item(make_agent, tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    memory = MemoryStore(str(tmp_path / "memory.json"), per_user_limit=1)
    with use_memory_store(lambda: memory):
        make_agent().intel_flow.auto_store_intel("remember a@corp.example b@corp.example 030 9012 0000")
    assert [e["value"] for e in memory.get_all_emails()] == ["a@corp.example"]
    assert len(memory.get_all_phones()) == 1  # the rejected second address did not stop the phone


def test_ip_addresses_and_link_numbers_are_not_stored_as_phone_numbers(make_agent, store):
    agent = make_agent()
    agent.intel_flow.auto_store_intel("merke dir die IP 192.168.100.200")
    assert store.get_all_phones() == []

    agent.session.conversation_history.append({
        "query": "server?",
        "response": (
            "Server 172.16.254.100, docs https://shop.example/item/12345-678-9012, "
            "hotline +49 40 822.268-0"
        ),
    })
    agent.intel_flow.auto_store_intel("remember those")
    (phone,) = store.get_all_phones()
    assert "".join(filter(str.isdigit, phone["value"])) == "49408222680"


def test_auto_store_never_breaks_the_answer(make_agent):
    def no_store():
        raise OSError("memory file locked")

    with use_memory_store(no_store):
        make_agent().intel_flow.auto_store_intel(f"remember {EMAIL}")


def test_memory_context_of_an_empty_and_a_broken_store(make_agent, store):
    flow = make_agent().intel_flow
    assert flow.memory_store_context() == "💾 Memory Store: No entries saved."

    def no_store():
        raise OSError("memory file locked")

    with use_memory_store(no_store):
        assert flow.memory_store_context() == "💾 Memory Store: Error retrieving data."


def test_memory_context_lists_every_category_and_caps_long_ones(make_agent, tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    memory = MemoryStore(str(tmp_path / "memory.json"))
    for i in range(12):
        memory.remember_ip(f"192.0.2.{i}")
    for i in range(6):
        memory.add_note(f"note {i} " + "n" * 200)
    memory.remember_phone("+49 30 90120000")
    memory.remember_username("jane")
    memory.remember_domain("corp.example")
    with use_memory_store(lambda: memory):
        context = make_agent().intel_flow.memory_store_context()

    assert "📧" not in context  # an empty category has no header
    assert "🌐 IP addresses (12):" in context and "... and 2 more" in context
    assert context.count("192.0.2.") == 10
    assert "📝 Notes (6):" in context and "... and 1 more" in context
    assert "n" * 93 + "..." in context and "n" * 94 not in context  # 100 characters of each note
    assert "👤 Usernames (1):\n  • jane" in context and "🔗 Domains (1):\n  • corp.example" in context
    assert context.index("📱") < context.index("🌐") < context.index("👤") < context.index("🔗") < context.index("📝")


def _stored_status(store, breach_info, vuln_info):
    store.remember_email(EMAIL)
    store.update_email_breach_info(EMAIL, breach_info, vuln_info)


def test_memory_context_shows_the_breach_status_of_each_email(make_agent, store):
    from core.osint.email_intel import EmailIntelligence
    from core.osint.email_vuln import EmailVulnerabilityIntel

    flow = make_agent().intel_flow

    def status_of(reply):
        store.clear_all()
        _stored_status(
            store,
            EmailIntelligence().check_data_breaches(EMAIL, reply),
            EmailVulnerabilityIntel().check_vulnerability(EMAIL, reply),
        )
        return flow.memory_store_context()

    store.remember_email(EMAIL)
    assert flow.memory_store_context().endswith(f"  • {EMAIL}")  # never scanned: no verdict
    assert f"{EMAIL} ✅ CLEAN" in status_of(_sources())
    assert f"{EMAIL} ❔ UNKNOWN" in status_of(_sources(failed=["hibp", "leakcheck"]))

    breaches = [{"Name": name, "Source": "HIBP"} for name in ("Adobe", "LinkedIn", "Dropbox", "Canva", "Zynga")]
    compromised = status_of(_sources(breaches))
    assert f"{EMAIL} ⚠️ COMPROMISED (5 breaches, " in compromised
    assert "Breaches: Adobe, LinkedIn, Dropbox (+2 more)" in compromised


def test_memory_context_marks_a_leak_only_email_as_exposed(make_agent, store):
    _stored_status(
        store,
        {"pwned": False, "breach_count": 0},
        {"vulnerable": True, "leak_count": 1, "found_in": ["combo.txt"], "severity": "high"},
    )
    assert f"{EMAIL} ⚠️ EXPOSED" in make_agent().intel_flow.memory_store_context()


# --- conversation context ------------------------------------------------------

def test_conversation_context_is_empty_without_history_results_or_pages(make_agent):
    assert make_agent().context_builder.build_conversation_context() == ""


def test_conversation_context_puts_the_last_exchange_first_and_drops_old_ones(make_agent):
    agent = make_agent(history_chars=4000)
    for i in range(1, 5):
        agent.session.conversation_history.append({"query": f"question {i}", "response": f"answer {i}"})
    context = agent.context_builder.build_conversation_context()

    assert context.startswith("--- Last question/answer ---\nQuestion: question 4\nAnswer: answer 4")
    assert "--- Earlier questions/answers ---\nQuestion: question 2\nAnswer: answer 2\n\nQuestion: question 3" in context
    assert "question 1" not in context  # only the two exchanges before the last one


def test_conversation_context_with_one_exchange_has_no_earlier_section(make_agent):
    agent = make_agent(history_chars=4000)
    agent.session.conversation_history.append({"query": "only", "response": "one"})
    context = agent.context_builder.build_conversation_context()
    assert "Question: only\nAnswer: one" in context and "Earlier" not in context


def test_conversation_context_includes_only_pages_that_belong_to_the_current_results(make_agent):
    agent = make_agent(history_chars=4000)
    agent.session.set_search_results([{"title": "A", "url": "https://a.example/", "snippet": "sa"}], "q")
    agent.session.loaded_pages_cache[1] = {"title": "A", "url": "https://a.example/", "content": "page body A"}
    agent.session.loaded_pages_cache[2] = {"title": "B", "url": "https://b.example/", "content": "stale body B"}
    context = agent.context_builder.build_conversation_context()

    lines = context.splitlines()
    search_start = lines.index("--- Search results ---")
    page_start = lines.index("--- Loaded page [1] ---")
    assert "URL: https://a.example/" in lines[search_start:page_start]
    assert lines[page_start + 1:page_start + 5] == [
        "Title: A", "URL: https://a.example/", "Content:", "page body A",
    ]
    assert "stale body B" not in context


def test_page_content_for_analysis_is_wrapped_once_and_loses_link_dumps(make_agent):
    builder = make_agent().context_builder
    page = (
        f"{EXTERNAL_CONTENT_START}\nReal text.\n\n\n\n"
        "--- Additional Subpages ---\nhttps://a.example/1\nhttps://a.example/2\n"
        "--- Contact Subpages ---\nhttps://a.example/contact\n"
        f"--- Footer ---\nImprint\n{EXTERNAL_CONTENT_END}"
    )
    prepared = builder.prepare_page_content_for_analysis(page, max_tokens=500)

    assert prepared.startswith(EXTERNAL_CONTENT_START + "\n") and prepared.endswith("\n" + EXTERNAL_CONTENT_END)
    assert prepared.count(EXTERNAL_CONTENT_START) == 1 and prepared.count(EXTERNAL_CONTENT_END) == 1
    assert "Real text." in prepared and "--- Footer ---\nImprint" in prepared
    assert "a.example" not in prepared and "\n\n\n" not in prepared


@pytest.mark.parametrize("content", [
    "", None, f"{EXTERNAL_CONTENT_START}\n \n{EXTERNAL_CONTENT_END}", "--- Additional Subpages ---\nhttps://a.example/1",
])
def test_page_without_usable_text_yields_no_wrapper(make_agent, content):
    assert make_agent().context_builder.prepare_page_content_for_analysis(content) == ""
