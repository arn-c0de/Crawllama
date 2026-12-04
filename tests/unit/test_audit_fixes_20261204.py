"""Regression tests for the 2026-12-04 audit follow-up fixes."""
import socket
from types import SimpleNamespace
from unittest.mock import patch

import pytest

# --- SafeFetcher: parser differential / IDN / redirects ---------------------

def test_backslash_authority_is_rejected():
    from utils.validators import validate_url_ssrf_safe_pinned

    ok, error, _ip = validate_url_ssrf_safe_pinned("http://127.0.0.1\\@example.com/", check_dns_rebinding=False)
    assert not ok and "backslash" in error


def test_pinned_adapter_refuses_a_different_prepared_host():
    import requests

    from utils.safe_fetch import _PinnedIPAdapter

    adapter = _PinnedIPAdapter("example.com", "93.184.216.34")
    prepared = requests.Request("GET", "http://127.0.0.1/").prepare()
    with patch("requests.adapters.HTTPAdapter.send", side_effect=AssertionError("must not send")):
        with pytest.raises(ValueError):
            adapter.send(prepared)


def test_pinned_adapter_pins_idn_hosts():
    import requests

    from utils.safe_fetch import _PinnedIPAdapter

    adapter = _PinnedIPAdapter("münchen.de", "203.0.113.9")
    prepared = requests.Request("GET", "http://münchen.de/x").prepare()
    with patch("requests.adapters.HTTPAdapter.send", return_value=requests.Response()) as send:
        adapter.send(prepared)
    sent = send.call_args[0][0]
    assert sent.url == "http://203.0.113.9/x"
    assert sent.headers["Host"] == "xn--mnchen-3ya.de"


def test_redirect_past_the_limit_is_not_resolved():
    import requests

    from utils.safe_fetch import SafeFetcher

    fetcher = SafeFetcher(use_robots=False, use_proxy=False, use_rate_limiting=False)
    redirect = requests.Response()
    redirect.status_code = 302
    redirect.headers["Location"] = "http://next.example/"
    redirect.raw = SimpleNamespace(close=lambda: None, release_conn=lambda: None)
    with patch.object(fetcher, "_request_with_retry", return_value=redirect), \
         patch.object(fetcher, "_assert_redirect_safe", side_effect=AssertionError("vetted extra hop")):
        with pytest.raises(requests.TooManyRedirects):
            fetcher._validate_and_follow_redirects("http://start.example/", "GET", 5, {}, max_redirects=0)


def test_proxy_decision_is_made_per_redirect_hop():
    from utils.safe_fetch import SafeFetcher

    fetcher = SafeFetcher(use_robots=False, use_proxy=False, use_rate_limiting=False)
    fetcher.proxies = {"http": "http://proxy:3128"}
    fetcher.proxy_validator = SimpleNamespace(should_use_proxy=lambda url: "internal" not in url)
    kwargs = {"proxies": {"http": "http://proxy:3128"}}
    fetcher._apply_proxy("http://internal.example/", kwargs)
    assert "proxies" not in kwargs
    fetcher._apply_proxy("http://public.example/", kwargs)
    assert kwargs["proxies"] == {"http": "http://proxy:3128"}


def test_ipv6_targets_match_no_proxy():
    from utils.proxy_validator import _ipv6_in_no_proxy

    assert _ipv6_in_no_proxy("::1", ["[::1]"])
    assert _ipv6_in_no_proxy("fd00::5", ["localhost", "fd00::/8"])
    assert not _ipv6_in_no_proxy("2001:db8::1", ["10.0.0.0/8"])


# --- Agent routing ------------------------------------------------------------

@pytest.mark.parametrize("query,expected", [
    ("Merke dir test@x.de", True),
    ("Kannst du dir das merken?", True),
    ("Ich möchte, dass du dir merkst: a@b.de", True),
    ("What is in the memory store?", False),
    ("What do you remember about those emails?", False),
])
def test_store_command_detection(query, expected):
    from core.agent.agent import _INTEL_STORE_RE

    assert bool(_INTEL_STORE_RE.search(query.lower())) is expected


def test_memory_query_regex_is_bounded():
    import time

    from core.agent.agent import is_memory_query

    start = time.perf_counter()
    is_memory_query("welche " + "hast du " * 3000 + "x")
    assert time.perf_counter() - start < 0.1


@pytest.mark.parametrize("reply,expected", [
    ("I choose none", None),
    ("Use the os-info tool", "os_info"),
    ("web search please", "web_search"),
])
def test_tool_choice_matches_whole_names(reply, expected):
    from core.agent.tools_flow import _parse_tool_choice

    assert _parse_tool_choice(reply, ["none", "web_search", "wiki_lookup", "os_info"]) == expected


def test_quick_result_reference_accepts_precise_forms():
    from core.agent.constants import QUICK_RESULT_REFERENCE_PATTERN as quick

    assert quick.search("quelle: 2") and quick.search("2. ergebnis")
    assert not quick.search("results 2024")


# --- OSINT ----------------------------------------------------------------------

def test_reno_nv_is_not_a_company():
    from core.osint.company_intel import CompanyIntelligence

    intel = CompanyIntelligence()
    assert not intel.is_company_intent("Reno, NV hotels")
    assert intel.is_company_intent("ASML NV")


def test_inconclusive_breach_check_keeps_last_checked(tmp_path):
    from core.memory_store import MemoryStore

    store = MemoryStore(memory_file=str(tmp_path / "memory.json"))
    store.remember_email("a@example.com")
    store.update_email_breach_info("a@example.com", {"pwned": True, "breach_count": 1}, None)
    entry = next(e for e in store.data["emails"] if e["value"] == "a@example.com")
    first = entry["metadata"]["breach_data"]["last_checked"]
    store.update_email_breach_info("a@example.com", {"pwned": False, "inconclusive": True}, None)
    assert entry["metadata"]["breach_data"]["last_checked"] == first
    assert entry["metadata"]["breach_data"]["hibp"]["pwned"] is True


def test_stored_null_breach_entries_do_not_crash():
    from core.agent.intel_flow import MemoryIntelFlow

    item = {"value": "a@example.com", "metadata": {"breach_data": {"hibp": None, "vulnerability": None}}}
    assert "UNKNOWN" in MemoryIntelFlow._format_email_entry(item)


def test_leakcheck_error_body_counts_as_failure():
    from core.osint.sources.leakcheck_source import LeakCheckBreachSource

    source = LeakCheckBreachSource({})
    response = SimpleNamespace(status_code=200, json=lambda: {"success": False, "error": "Limit reached"})
    with patch("requests.get", return_value=response), patch("time.sleep"):
        assert source._query_public("a@example.com") == []
    assert source.last_error

    source.last_error = None
    clean = SimpleNamespace(status_code=200, json=lambda: {"success": False, "error": "Not found"})
    with patch("requests.get", return_value=clean), patch("time.sleep"):
        source._query_public("a@example.com")
    assert source.last_error is None


@pytest.mark.parametrize("query,attrs", [
    ("email:a@b.com phonenumber:+49301234567", {"email": "a@b.com", "phone": "+49301234567"}),
    ("Recall election results 2024", {"recall_category": None}),
    ("recall email", {"recall_category": "emails"}),
    ("website:a.com site:a", {"site": "a", "text": "website:a.com"}),
])
def test_query_parser_edge_cases(query, attrs):
    from core.osint.query_parser import OSINTQueryParser

    parsed = OSINTQueryParser().parse(query)
    for name, value in attrs.items():
        assert getattr(parsed, name) == value


def test_ip_format_counts_failed_api_bodies_as_failures():
    from core.osint.ip_intel import IPIntelligence

    text = IPIntelligence().format_results({
        "ip": "8.8.8.8", "valid": True, "ip_type": "IPv4_Public",
        "service_results": {"ip_api": {"status": "fail"}, "ipwhois": {"success": True}},
    })
    assert "1/2 services" in text


def test_memory_search_finds_ipv6_in_any_spelling(tmp_path):
    from core.memory_store import MemoryStore

    store = MemoryStore(memory_file=str(tmp_path / "memory.json"))
    store.remember_ip("2001:db8::1")
    assert store.search("2001:DB8:0:0::1")["ips"]


# --- Infrastructure --------------------------------------------------------------

def test_blacklist_scheme_detection_and_scheme_patterns():
    from utils.domain_blacklist import DomainBlacklist

    blacklist = DomainBlacklist()
    blacklist.update_from_list([r"https://bad\.example/login"])
    assert blacklist.is_blacklisted("evil.tk/x?r=http://good.com")
    assert blacklist.is_blacklisted("https://bad.example/login?x=1")
    assert not blacklist.is_blacklisted("http://bad.example/login")


def test_loader_refuses_plugin_package_and_nested_modules():
    from core.unified_loader import UnifiedLoader

    loader = UnifiedLoader()
    for module_path in ("plugins", "plugins.sub.mod"):
        with pytest.raises(ValueError):
            loader.load_module(module_path)


def test_failing_plugin_cleanup_still_unloads():
    import sys
    import types

    from core.unified_loader import UnifiedLoader

    loader = UnifiedLoader()
    module = types.ModuleType("plugins.audit_boom")
    module.cleanup_plugin = lambda: (_ for _ in ()).throw(RuntimeError("boom"))
    sys.modules[module.__name__] = module
    loader._plugin_cache["audit_boom"] = module
    loader.unload_plugin("audit_boom")
    assert "audit_boom" not in loader._plugin_cache
    assert module.__name__ not in sys.modules


def test_registry_and_plugin_manager_stay_in_sync():
    from core.plugins import get_plugin_manager as shared
    from core.registry import GlobalRegistry
    from core.registry import get_plugin_manager as registry_manager

    before = registry_manager()
    shared.cache_clear()
    assert registry_manager() is shared() and registry_manager() is not before
    current = registry_manager()
    GlobalRegistry.clear("plugin_manager")
    assert registry_manager() is shared() and registry_manager() is not current


def test_registry_honors_explicit_plugin_manager_override(monkeypatch):
    from core.registry import GlobalRegistry

    monkeypatch.setattr(GlobalRegistry, "_instances", {})
    manager = object()
    GlobalRegistry.set("plugin_manager", manager)
    assert GlobalRegistry.get("plugin_manager") is manager


@pytest.mark.parametrize(("exception", "url_port", "use_proxy"), [
    ("8080", ":8080", False), ("8080", ":8443", True),
    ("443", "", False), ("8080", "", True),
])
def test_ipv6_proxy_exception_respects_port(monkeypatch, exception, url_port, use_proxy):
    from utils.proxy_validator import ProxyValidator

    validator = ProxyValidator()
    validator.proxies = {"https": "http://proxy.example.test"}
    monkeypatch.setenv("NO_PROXY", f"[2001:db8::1]:{exception}")
    assert validator.should_use_proxy(f"https://[2001:db8::1]{url_port}/") is use_proxy


def test_negative_key_expiry_is_refused(tmp_path):
    from core.api_key_manager import APIKeyManager

    manager = APIKeyManager(redis_url=None, storage_file=str(tmp_path / "keys.json"))
    with pytest.raises(ValueError):
        manager.generate_key("user", expiry_days=-1)


def test_log_file_is_created_owner_only(tmp_path):
    import os
    import stat

    from utils.logger import SecureRotatingFileHandler

    if os.name != "posix":
        pytest.skip("POSIX permissions")
    path = tmp_path / "app.log"
    old_umask = os.umask(0o022)
    try:
        handler = SecureRotatingFileHandler(path)
        handler.close()
    finally:
        os.umask(old_umask)
    assert stat.S_IMODE(path.stat().st_mode) == 0o600


def test_openai_compatible_client_handles_empty_choices():
    from core.cloud_llm_client import _OpenAICompatibleClient

    client = object.__new__(_OpenAICompatibleClient)
    client.model, client.provider, client.display_name = "m", "p", "P"
    client.temperature, client.max_tokens = 0.1, 10
    client._preflight_truncate = lambda messages: messages
    client.client = SimpleNamespace(chat=SimpleNamespace(completions=SimpleNamespace(
        create=lambda **kw: SimpleNamespace(choices=[], usage=None))))
    with patch("core.cloud_llm_client._emit_openai_style_usage"):
        assert client.chat([{"role": "user", "content": "hi"}]) == ""


def test_api_search_strips_ranking_operators(monkeypatch):
    from tools import web_search

    sent = {}

    def fake_get(url, headers, params, timeout):
        sent.update(params)
        return SimpleNamespace(raise_for_status=lambda: None, json=lambda: {"web": {"results": []}})

    monkeypatch.setattr("requests.get", fake_get)
    web_search.brave_search("python ranking:osint", api_key="k")
    assert sent["q"] == "python"


def test_dns_helper_reports_internal_names_as_none():
    from utils.validators import resolve_public_addresses

    with patch("utils.validators._resolve_hostname_with_timeout",
               return_value=[(socket.AF_INET, None, None, None, ("10.0.0.1", 0))]):
        assert resolve_public_addresses("intranet.example") is None
    with patch("utils.validators._resolve_hostname_with_timeout", side_effect=socket.gaierror()):
        assert resolve_public_addresses("missing.example") == []


# --- Merge review follow-up ---------------------------------------------------

@pytest.mark.parametrize("query,expected", [
    ("show memory usage of chrome", False),
    ("list memory leaks in python", False),
    ("Do you remember who won the 1990 World Cup?", False),
    ("erinnerst du dich an den WM-Sieger 1990", False),
    ("what is in memory of chrome", False),
    ("do you remember", True),
    ("what do you remember about me?", True),
    ("erinnerst du dich?", True),
    ("show your memory please", True),
    ("what have you stored so far?", True),
    ("was hast du dir über mich gemerkt", True),
])
def test_memory_query_must_end_with_the_memory_phrase(query, expected):
    from core.agent.agent import is_memory_query

    assert is_memory_query(query) is expected


@pytest.mark.parametrize("query,expected", [
    ("email: max@firma.de", True),
    ("email:max@firma.de", True),
    ("email: is the best channel", False),
    ("site: in Google", False),
])
def test_email_operator_with_space_routes_like_the_parser(query, expected):
    from core.agent.constants import has_osint_operators
    from core.osint.query_parser import OSINTQueryParser

    assert has_osint_operators(query) is expected
    if expected:
        assert OSINTQueryParser().parse(query).email == "max@firma.de"


def test_indexed_breach_list_is_not_counted_twice(tmp_path, monkeypatch):
    from core.osint.email_vuln import EmailVulnerabilityIntel

    breaches = tmp_path / "data" / "breaches"
    breaches.mkdir(parents=True)
    (breaches / "combo.txt").write_text("a@b.de:secret\n")
    (breaches / "extra.txt").write_text("a@b.de:other\n")
    (breaches / "breach_index.db").write_bytes(b"")
    monkeypatch.chdir(tmp_path)
    manager_results = {
        "sources_queried": ["local_db"],
        "sources_failed": [],
        "breaches": [{"Name": "combo.txt", "Title": "combo.txt", "Source": "LocalDB"}],
    }
    sources, answered = EmailVulnerabilityIntel()._collect_breach_sources("a@b.de", manager_results)
    assert answered
    assert len(sources) == 2
    assert {s["source"] for s in sources} == {"LocalDB", "Local List: extra.txt"}


def test_refused_osint_type_reserves_no_quota(tmp_path):
    from core.osint.compliance import OSINTCompliance

    compliance = OSINTCompliance(
        log_dir=str(tmp_path), config={"osint": {"email_search_limit": 5, "phone_search_limit": 0}}
    )
    compliance.accept_terms()
    allowed, reason = compliance.check_query("email:a@b.de phone:+4930123", "default", ["email_search", "phone_search"])
    assert not allowed and "phone_search" in reason
    # The refused query reserved nothing: all 5 email slots are still free
    for _ in range(5):
        assert compliance._reserve_request("default", "email_search")
    assert not compliance._reserve_request("default", "email_search")


async def test_reload_succeeds_when_a_dependent_fails(tmp_path, monkeypatch):
    import json

    from api.routers import plugins as router
    from tests.unit.test_plugin_system import SIMPLE, _setup

    manager = _setup(tmp_path, {
        "base_dep": SIMPLE,
        "child": '''
            from core.plugins import Plugin

            class Child(Plugin):
                dependencies = ("base_dep",)
        ''',
    })
    assert manager.load_plugin("child") is not None
    config = tmp_path / "config.json"
    data = json.loads(config.read_text())
    data["plugins"]["child"]["sha256"] = "0" * 64
    config.write_text(json.dumps(data))
    async def finish_two_reloads(func, name):
        result = func(name)
        assert manager.last_reload_failed_dependents == ["child"]
        assert manager.reload_plugin(name) is not None
        return result

    monkeypatch.setattr(router, "get_plugin_manager", lambda: manager)
    monkeypatch.setattr(router.asyncio, "to_thread", finish_two_reloads)
    response = await router.reload_plugin("base_dep")
    assert response["failed_dependents"] == ["child"]
    assert manager.last_reload_failed_dependents == []
    assert manager.get_loaded_plugins() == ["base_dep"]


def test_memory_phone_search_needs_a_phone_shaped_query(tmp_path):
    from core.memory_store import MemoryStore

    store = MemoryStore(memory_file=str(tmp_path / "m.json"))
    # Digits pulled out of other text are not a phone number
    assert store.remember_phone("+49 30 1202 4123")
    assert store.search("user12024@x.de")["phones"] == []
    assert store.search("bericht 12024")["phones"] == []
    assert len(store.search("030 1202 4123")["phones"]) == 1


def test_registry_clear_shuts_plugins_down():
    from core.plugins import get_plugin_manager as shared
    from core.registry import GlobalRegistry

    calls = []
    shared.cache_clear()
    assert not GlobalRegistry.has("plugin_manager")
    assert "plugin_manager" not in GlobalRegistry.list_instances()
    assert GlobalRegistry.get("plugin_manager") is shared()
    assert GlobalRegistry.has("plugin_manager")
    assert GlobalRegistry.list_instances().count("plugin_manager") == 1
    shared().shutdown_all = lambda: calls.append("shutdown")
    GlobalRegistry.clear("plugin_manager")
    assert calls == ["shutdown"]
    assert shared.peek() is None
    assert not GlobalRegistry.has("plugin_manager")
    assert "plugin_manager" not in GlobalRegistry.list_instances()


@pytest.mark.parametrize("query,expected", [
    ("what were the results 10 years ago", []),
    ("ergebnisse 5 tage", []),
    ("results 50%", []),
    ("zeige ergebnis 2", [2]),
    ("sources 1-3", [1, 2, 3]),
])
def test_result_number_followed_by_unit_is_no_reference(query, expected):
    from core.agent.constants import QUICK_RESULT_REFERENCE_PATTERN, extract_result_numbers

    assert extract_result_numbers(query) == expected
    assert bool(QUICK_RESULT_REFERENCE_PATTERN.search(query)) is bool(expected)
