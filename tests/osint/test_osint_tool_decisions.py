"""OSINT tool: compliance gates, batch results, report sections, suggestions, GitHub source."""
from functools import partial
from types import SimpleNamespace

import pytest

from core.memory.store import MemoryStore, use_memory_store
from core.osint.compliance import OSINTCompliance
from core.osint.query_enhancer import QueryEnhancer
from core.osint.sources import BreachManager
from core.osint.sources.github_source import GitHubLeakSource
from core.osint.sources.paste_source import PasteBreachSource
from tools import osint_tool
from tools.osint_formatting import _format_intelligence_sections
from tools.osint_tool import OSINTTool


class _LLM:
    """An LLM client that answers every prompt with the given text (or fails)."""

    def __init__(self, reply):
        self.reply = reply
        self.prompts = 0

    def generate(self, prompt, system_prompt=None):
        self.prompts += 1
        if isinstance(self.reply, Exception):
            raise self.reply
        return self.reply


@pytest.fixture
def make_tool(tmp_path, monkeypatch):
    """OSINTTool with its audit log and quota database under tmp_path and stubbed lookups."""
    monkeypatch.setattr(osint_tool, "OSINTCompliance", partial(OSINTCompliance, str(tmp_path / "osint")))

    def build(config=None, accept_terms=True, llm=None):
        tool = OSINTTool(llm or _LLM(""), config or {})
        if accept_terms:
            tool.accept_terms()
        tool.analyzed = []

        def analyze(kind, value, *args, **kwargs):
            tool.analyzed.append((kind, value))
            if "crash" in value:
                raise RuntimeError("lookup crashed")
            if kind == "email":
                valid = "@" in value
                return {"email": value, "valid": valid, "disposable": "trash" in value,
                        "domain": value.split("@")[-1], "variations": ["v1", "v2"] if valid else []}
            if kind == "phone":
                if not value.startswith("+"):
                    return {"input": value, "valid": False, "type": None, "country": None, "formatted": None}
                mobile = value.startswith("+4915")
                return {"input": value, "valid": True, "formatted": value, "type": "mobile" if mobile else "fixed_line",
                        "country": "Germany" if value.startswith("+49") else "Austria"}
            return {kind: value, "valid": True}

        for kind in ("email", "phone", "domain", "ip", "social"):
            stub = SimpleNamespace(analyze=partial(analyze, kind))
            if kind == "phone":
                stub.analyze_phone = partial(analyze, kind)
            setattr(tool, f"{kind}_intel", stub)
        return tool

    return build


# --- gates ---------------------------------------------------------------------

def test_disabled_osint_answers_nothing_and_uses_no_quota(make_tool):
    tool = make_tool({"osint": {"enabled": False, "general_osint_limit": 1}})
    assert tool.process_query("email:a@corp.example") == {"error": "OSINT features disabled"}
    assert tool.analyzed == []
    tool.enabled = True
    assert "error" not in tool.process_query("corp.example history")  # the single slot was still free


def test_query_without_accepted_terms_is_refused_with_the_terms(make_tool):
    tool = make_tool(accept_terms=False)
    result = tool.process_query("email:a@corp.example")
    assert result["error"] == "Query not allowed" and "terms" in result["reason"].lower()
    assert result["terms"] == tool.compliance.display_terms()
    assert tool.analyzed == []


@pytest.mark.parametrize("query", ["how to hack corp.example", "email:a@corp.example passwords"])
def test_prohibited_query_is_refused_before_any_lookup(make_tool, query):
    tool = make_tool()
    result = tool.process_query(query)
    assert result["reason"] == "Query contains prohibited content"
    assert tool.analyzed == []


def test_hourly_limit_refuses_the_next_query_and_names_the_limit(make_tool):
    tool = make_tool({"osint": {"general_osint_limit": 2}})
    assert "error" not in tool.process_query("corp.example founders")
    assert "error" not in tool.process_query("corp.example revenue")
    refused = tool.process_query("corp.example address")
    assert refused["error"] == "Query not allowed" and refused["reason"] == "Rate limit exceeded for general_osint"
    assert tool.get_usage_stats()  # the refusal itself does not break the statistics


def test_single_lookups_respect_their_own_limit(make_tool):
    tool = make_tool({"osint": {"phone_search_limit": 1}})
    tool.social_intel.search_username_across_platforms = lambda username, platforms: {"username": username}

    assert tool.analyze_phone("+4930901200")["valid"] is True
    assert tool.analyze_phone("+4930901201") == {
        "error": "Query not allowed", "reason": "Rate limit exceeded for phone_search",
    }
    assert tool.analyze_social_username("spy")["reason"] == "Query contains prohibited content"
    assert tool.analyze_social_username("jane") == {"username": "jane"}
    assert tool.analyzed == [("phone", "+4930901200")]


# --- batches -------------------------------------------------------------------

def test_email_batch_counts_summarizes_and_keeps_going_after_errors(make_tool):
    tool = make_tool({"osint": {"email_search_limit": 4}})
    batch = tool.analyze_emails_batch(
        ["a@corp.example", "b@trash.example", "not-an-address", "crash@corp.example", "late@corp.example"]
    )

    assert (batch["total"], batch["analyzed"]) == (5, 3)
    assert batch["summary"] == {"valid": 2, "invalid": 1, "disposable": 1, "total_variations": 4}
    assert batch["results"][3] == {"email": "crash@corp.example", "error": "lookup crashed"}
    # the fifth address is over the limit: listed with the reason, never looked up
    assert batch["results"][4] == {
        "email": "late@corp.example", "error": "Query not allowed", "reason": "Rate limit exceeded for email_search",
    }
    assert ("email", "late@corp.example") not in tool.analyzed


def test_batch_reuses_an_earlier_result_without_a_second_quota_slot(make_tool):
    tool = make_tool({"osint": {"email_search_limit": 1}})
    first = {"email": "a@corp.example", "valid": True, "variations": ["v"]}
    batch = tool.analyze_emails_batch(["a@corp.example", "b@corp.example"], precomputed={"a@corp.example": first})

    assert batch["analyzed"] == 2 and batch["results"][0] is first
    assert tool.analyzed == [("email", "b@corp.example")]
    assert batch["summary"]["total_variations"] == 3


def test_phone_batch_summary_counts_line_types_and_lists_countries_sorted(make_tool):
    tool = make_tool()
    batch = tool.analyze_phones_batch(["+4915112345678", "+4930901200", "+4312345678", "12"])

    assert batch["summary"] == {
        "valid": 3, "invalid": 1, "mobile": 1, "landline": 2, "countries": ["Austria", "Germany"],
    }
    text = "\n".join(_format_intelligence_sections({"intelligence": {"phone_batch": batch}}))
    assert "Total Phones Analyzed: 4/4" in text
    assert "🌍 Countries: Austria, Germany" in text
    assert "1. ✅ +4915112345678 - Germany (mobile)" in text
    assert "4. ❌ 12 - Unknown (Unknown)" in text  # an invalid number has no country or type


def test_email_batch_section_shows_failed_and_disposable_rows(make_tool):
    tool = make_tool()
    batch = tool.analyze_emails_batch(["a@corp.example", "b@trash.example", "crash@corp.example"])
    text = "\n".join(_format_intelligence_sections({"intelligence": {"email_batch": batch}}))

    assert "Total Emails Analyzed: 2/3" in text and "🗑️  Disposable: 1" in text
    assert "1. ✅  a@corp.example - corp.example" in text
    assert "2. ✅ 🗑️ b@trash.example - trash.example" in text
    assert "3. ❌ crash@corp.example: lookup crashed" in text


# --- query types ---------------------------------------------------------------

@pytest.mark.parametrize("query,expected", [
    ("site:github.com python", "advanced_search"),
    ("inurl:admin corp", "advanced_search"),
    ("corp example history", "general_search"),
    ("python", "general_search"),
    ("2026", "general_search"),
    ("3.14", "general_search"),
    ("john_doe", "social_intelligence"),
    ("jdoe92", "social_intelligence"),
    ("@jane", "social_intelligence"),
    ("write to bob@acme.example please", "general_search"),
    ("192.0.2.7", "ip_intelligence"),
    ("2001:db8::1", "ip_intelligence"),
])
def test_query_type_of_unmarked_queries(make_tool, query, expected):
    tool = make_tool()
    assert tool._determine_query_type(tool.query_parser.parse(query)) == expected


def test_social_search_reports_counts_and_a_failed_lookup(make_tool):
    tool = make_tool()
    tool.social_intel.analyze = lambda username: {
        "username": username, "summary": {"platforms_with_presence": 2, "total_platforms_checked": 9},
    }
    found = tool.process_query("username:@jane")["intelligence"]["social"]
    assert (found["username"], found["platforms_found"], found["total_platforms"]) == ("jane", 2, 9)

    def offline(username):
        raise ConnectionError("offline")

    tool.social_intel.analyze = offline
    failed = tool.process_query("username:jane")["intelligence"]["social"]
    assert failed == {"error": "Social intelligence search failed: offline", "username": "jane"}
    text = "\n".join(_format_intelligence_sections({"intelligence": {"social": failed}}))
    assert "Error: Social intelligence search failed: offline" in text and "Platforms Found" not in text


def test_memory_command_is_answered_without_lookups_or_suggestions(make_tool, tmp_path):
    llm = _LLM("site: corp.example")
    tool = make_tool(llm=llm)
    memory = MemoryStore(str(tmp_path / "memory.json"))
    with use_memory_store(lambda: memory):
        result = tool.process_query("remember email:a@corp.example")
    assert result["memory_operation"]["success"] is True
    assert [e["value"] for e in memory.get_all_emails()] == ["a@corp.example"]
    assert result["intelligence"] == {} and result["suggestions"] == {}
    assert tool.analyzed == [] and llm.prompts == 0


def test_failing_llm_leaves_the_intelligence_intact(make_tool):
    tool = make_tool(llm=_LLM(TimeoutError("model busy")))
    result = tool.process_query("domain:corp.example")
    assert result["intelligence"]["domain"] == {"domain": "corp.example", "valid": True}
    assert result["suggestions"] == {"entity_type": "topic", "variations": [], "operators": {}}

    tool.query_enhancer = None  # a missing enhancer is no reason to lose the result either
    assert tool.process_query("domain:corp.example")["suggestions"] == {}


# --- osint_search text ---------------------------------------------------------

def test_osint_search_shows_the_terms_until_they_are_accepted(make_tool, tmp_path):
    text = osint_tool.osint_search("domain:corp.example", {"llm": {"model": "demo"}})
    assert text == OSINTCompliance(str(tmp_path / "osint")).display_terms()


def test_osint_search_reports_a_refused_query_with_its_reason(make_tool, monkeypatch):
    make_tool()  # accepts the terms in the shared log directory
    text = osint_tool.osint_search("how to hack corp.example", None)
    assert text == "Error: Query not allowed\nReason: Query contains prohibited content"
    assert osint_tool.osint_search("anything", {"osint": {"enabled": False}}) == (
        "Error: OSINT features disabled\nReason: Unknown"
    )


# --- sections ------------------------------------------------------------------

def test_social_section_lists_profiles_and_platforms_without_an_answer():
    text = "\n".join(_format_intelligence_sections({"intelligence": {"social": {
        "username": "jane", "platforms_found": 2, "total_platforms": 9,
        "social_intelligence": {
            "platforms_found": [
                {"platform": "github", "profile_data": {"display_name": "Jane D.", "followers": 12}},
                {"platform": "reddit", "profile_data": None},
            ],
            "platforms_unchecked": ["mastodon"],
            "summary": {"total_platforms_checked": 9},
        },
    }}}))
    assert "Platforms Found: 2 / 9" in text
    assert "✓ Github - Jane D. (12 followers)" in text and "  ✓ Reddit\n" in text
    assert "No answer from: mastodon" in text and "Summary: Searched 9 platforms" in text


def test_social_section_without_profiles_says_so():
    text = "\n".join(_format_intelligence_sections({"intelligence": {"social": {
        "username": "jane", "social_intelligence": {"platforms_found": []},
    }}}))
    assert "Platforms Found: 0 / 0" in text and "No profiles found on searched platforms" in text
    assert "Profiles Found:" not in text and "Summary" not in text


def test_failed_ip_lookup_is_shown_as_an_error_not_as_a_report():
    lines = _format_intelligence_sections({"intelligence": {"ip": {"error": "IP intelligence search failed: x", "ip": "1"}}})
    assert lines == ["❌ IP Analysis Error: IP intelligence search failed: x"]


def test_suggestions_show_three_variations_and_every_operator():
    text = "\n".join(_format_intelligence_sections({"suggestions": {
        "variations": ["v1", "v2", "v3", "v4"], "operators": {"site": "corp.example", "filetype": "pdf"},
    }}))
    assert "• v3" in text and "v4" not in text
    assert "• site: corp.example" in text and "• filetype: pdf" in text
    only_operators = _format_intelligence_sections({"suggestions": {"variations": [], "operators": {"site": "x.example"}}})
    assert only_operators == ["═══ AI Suggestions ═══", "Suggested Operators:", "  • site: x.example"]


# --- query enhancer --------------------------------------------------------------

def test_variations_lose_list_markers_but_keep_leading_numbers_of_the_query():
    reply = "1. Jane Doe engineer\n2) Jane Doe developer\n- Jane Doe CTO\n\n3M company history\n2024 earnings Jane\nJane Doe"
    enhancer = QueryEnhancer(_LLM(reply))
    assert enhancer.generate_variations("Jane Doe", max_variations=5) == [
        "Jane Doe engineer", "Jane Doe developer", "Jane Doe CTO", "3M company history", "2024 earnings Jane",
    ]
    assert len(enhancer.generate_variations("Jane Doe", max_variations=2)) == 2


def test_only_known_operators_are_suggested():
    reply = 'Here you go:\nsite: linkedin.com\nintext: "contact"\ncache: old\n# filetype: pdf\nhttps://evil.example\n'
    assert QueryEnhancer(_LLM(reply)).suggest_operators("find Jane") == {"site": "linkedin.com", "intext": "contact"}


@pytest.mark.parametrize("reply", [RuntimeError("model gone"), None])
def test_unusable_model_reply_yields_no_suggestions(reply):
    enhancer = QueryEnhancer(_LLM(reply))
    assert enhancer.generate_variations("Jane Doe") == []
    assert enhancer.suggest_operators("Jane Doe") == {}
    assert enhancer.identify_entity_type("Jane Doe") == "topic"


@pytest.mark.parametrize("query,expected", [
    ("jane@corp.example", "email"), ("+49 (30) 9012-0000", "phone"), ("corp.example", "domain"),
])
def test_obvious_entities_are_classified_without_the_model(query, expected):
    llm = _LLM(AssertionError("the model was asked"))
    assert QueryEnhancer(llm).identify_entity_type(query) == expected
    assert llm.prompts == 0


@pytest.mark.parametrize("reply,expected", [(" Person\n", "person"), ("It is a company.", "topic"), ("", "topic")])
def test_model_classification_is_limited_to_the_known_types(reply, expected):
    assert QueryEnhancer(_LLM(reply)).identify_entity_type("Jane Doe") == expected


# --- GitHub and paste sources -------------------------------------------------------

class _Reply:
    def __init__(self, status_code=200, payload=None):
        self.status_code, self.payload = status_code, payload

    def json(self):
        if isinstance(self.payload, Exception):
            raise self.payload
        return self.payload


@pytest.fixture
def github(monkeypatch):
    """GitHubLeakSource with a token; returns (source, sent requests, set_reply)."""
    sent = []
    state = {"reply": _Reply(404)}

    def request_provider(method, url, **kwargs):
        sent.append((method, url, kwargs))
        return state["reply"]

    monkeypatch.setenv("GITHUB_TOKEN", "ghp_test")
    monkeypatch.setattr("core.osint.sources.base.request_provider", request_provider)
    monkeypatch.setattr("core.osint.sources.base.time.sleep", lambda seconds: None)
    return GitHubLeakSource(), sent, lambda *args: state.update(reply=_Reply(*args))


def test_github_source_without_token_is_skipped_entirely(github, monkeypatch):
    source, sent, _ = github
    monkeypatch.delenv("GITHUB_TOKEN")
    assert source.is_configured() is False
    assert source.query("a@corp.example") == [] and sent == []


def test_github_hit_summarizes_the_count_and_up_to_five_locations(github):
    source, sent, reply = github
    items = [{"repository": {"full_name": f"org/repo{i}"}, "path": f"conf/{i}.env"} for i in range(7)]
    items[1] = {"repository": {}, "path": "orphan.txt"}  # incomplete entries are left out
    reply(200, {"total_count": 42, "items": items})

    (hit,) = source.query("a&b=c@corp.example")
    assert "42 GitHub code search result(s)" in hit.description and hit.is_sensitive
    assert hit.metadata == {"examples": ["org/repo0:conf/0.env", "org/repo2:conf/2.env", "org/repo3:conf/3.env", "org/repo4:conf/4.env"]}
    assert source.last_error is None
    # the address travels as an encoded parameter, never inside the URL
    (method, url, kwargs), = sent
    assert url == "https://api.github.com/search/code"
    assert kwargs["params"] == {"q": '"a&b=c@corp.example" in:file'}
    assert kwargs["headers"]["Authorization"] == "Bearer ghp_test"


@pytest.mark.parametrize("payload", [{"total_count": 0, "items": []}, {"total_count": 3}, {}])
def test_github_reply_without_items_is_a_clean_answer(github, payload):
    source, _, reply = github
    reply(200, payload)
    assert source.query("a@corp.example") == [] and source.last_error is None


@pytest.mark.parametrize("status,payload,error", [
    (403, None, "HTTP 403"),
    (500, None, "HTTP 500"),
    (200, ValueError("not json"), "ValueError"),
    (200, ["unexpected"], "AttributeError"),
])
def test_github_failure_is_recorded_so_it_cannot_pass_as_clean(github, status, payload, error):
    source, _, reply = github
    reply(status, payload)
    assert source.query("a@corp.example") == []
    assert source.last_error == error

    manager = BreachManager()
    manager.register_source(source)
    assert manager.query_all("a@corp.example")["sources_failed"] == ["github"]


def test_unimplemented_paste_source_is_never_counted_as_an_answer():
    manager = BreachManager()
    manager.register_source(PasteBreachSource())
    result = manager.query_all("a@corp.example")
    assert result["sources_queried"] == [] and result["breaches"] == []
