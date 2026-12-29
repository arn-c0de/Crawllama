"""Regression tests for the logic errors found in the 1.4.12-fixes review."""
import gc
import threading
from unittest.mock import Mock

import pytest

from api import runtime
from api.sessions import PrincipalSessions
from core import llm_client
from core.agent.agent import _INTEL_STORE_RE
from core.agent.osint_flow import OSINTFlow
from core.llm_client import OllamaClient
from core.memory.store import MemoryStore
from core.osint import OSINTCompliance, OSINTQueryParser, domain_intel
from core.osint.domain_intel import DomainIntelligence
from utils.text_cleaner import TextCleaner

# --- clean_html with html.parser keeps every unclosed block -----------------

def test_clean_html_keeps_unclosed_paragraphs():
    html = ("<p>First paragraph is long enough here"
            "<p>Second paragraph is long enough too"
            "<p>Third paragraph is long enough also")
    text = TextCleaner().clean_html(html)
    assert "First paragraph" in text
    assert "Second paragraph" in text
    assert "Third paragraph" in text


def test_clean_html_keeps_unclosed_list_items_once():
    html = "<ul><li>Erster Listenpunkt mit Text<li>Zweiter Listenpunkt mit Text</ul>"
    text = TextCleaner().clean_html(html)
    assert text.count("Erster Listenpunkt") == 1
    assert text.count("Zweiter Listenpunkt") == 1


def test_clean_html_keeps_inline_spacing_and_skips_comments():
    html = "<div><p>ein <b>fetter</b> Text , lang genug</p><!-- geheimer Kommentar --></div>"
    text = TextCleaner().clean_html(html)
    assert "ein fetter Text, lang genug" in text
    assert "Kommentar" not in text


# --- a long multi-hop run no longer stalls other principals -----------------

def test_waiting_for_memory_lock_does_not_hold_agent_lock(tmp_path, monkeypatch):
    monkeypatch.setattr(runtime, "agent", None)
    monkeypatch.setattr(runtime, "sessions", PrincipalSessions(base_dir=tmp_path / "sessions"))
    monkeypatch.setattr(runtime, "memory_store", MemoryStore(str(tmp_path / "memory.json")))

    done = []

    def legacy_query():
        runtime.run_with_agent_lock(lambda: done.append("dev"), principal_id="dev")

    # A multi-hop query of the main key holds the legacy memory lock.
    with runtime.principal_memory("dev"):
        waiting = threading.Thread(target=legacy_query, daemon=True)
        waiting.start()
        waiting.join(0.2)
        assert waiting.is_alive()  # the main key's standard query waits ...

        other = threading.Thread(
            target=runtime.run_with_agent_lock,
            args=(lambda: done.append("other"),),
            kwargs={"principal_id": "someone-else"},
            daemon=True,
        )
        other.start()
        other.join(5)
        assert not other.is_alive()  # ... without blocking other principals
        assert done == ["other"]

    waiting.join(5)
    assert done == ["other", "dev"]


# --- German store requests with e-mail addresses ----------------------------

@pytest.mark.parametrize("query", [
    "kannst du dir max@firma.de merken?",
    "ich möchte, dass du dir max@firma.de merkst",
    "bitte speichern: max@firma.de",
    "merke dir max@firma.de",
])
def test_store_requests_with_addresses_are_recognised(query):
    assert _INTEL_STORE_RE.search(query.lower())


@pytest.mark.parametrize("query", [
    "was hast du dir gemerkt?",
    "kannst du das. dann merken",
    "wer ist angela merkel?",
])
def test_questions_are_not_store_requests(query):
    assert not _INTEL_STORE_RE.search(query.lower())


# --- IDN domains keep ß (IDNA 2008, like the fetcher) -----------------------

@pytest.mark.parametrize("domain, expected", [
    ("straße.de", "xn--strae-oqa.de"),
    ("https://München.de/pfad", "xn--mnchen-3ya.de"),
    ("Example.COM.", "example.com"),
])
def test_clean_domain_uses_idna_2008(domain, expected):
    assert DomainIntelligence()._clean_domain(domain) == expected


# --- Tor mode is reported as such, not as "no public address" ----------------

def test_tor_mode_reports_tor_not_missing_address(monkeypatch):
    monkeypatch.setattr(domain_intel, "tor_blocks_local_lookup", lambda operation: True)
    results = DomainIntelligence().analyze_domain("example.com")
    assert results["valid"] is True
    assert any("Tor mode" in error for error in results["errors"])
    assert not any("No public address" in error for error in results["errors"])
    assert "Tor mode" in results["ssl_info"]["note"]


# --- unloading at exit respects keep_alive and is opt-in --------------------

@pytest.mark.parametrize("keep_alive, unload_on_exit, expected", [
    ("10m", False, False),   # opt-in
    ("10m", True, True),
    (0, True, True),
    (-1, True, False),       # "never unload"
    ("-1m", True, False),
    (None, True, False),     # Ollama's own setting
])
def test_unload_at_exit_only_when_asked_and_finite(keep_alive, unload_on_exit, expected):
    client = OllamaClient(keep_alive=keep_alive, unload_on_exit=unload_on_exit)
    client._model_used = True
    assert client._should_unload_at_exit() is expected


def test_unused_model_is_never_unloaded_at_exit():
    client = OllamaClient(unload_on_exit=True)
    assert client._should_unload_at_exit() is False


def test_clean_html_keeps_parent_fragments_around_nested_block():
    html = "<article>First part.<p>Middle paragraph goes here.</p>Last part.</article>"
    assert TextCleaner().clean_html(html) == "First part. Middle paragraph goes here. Last part."


@pytest.mark.parametrize("lookup", ["domain:example.org", "site:example.org", "username:example"])
def test_mixed_lookup_reserves_general_and_email_quota_atomically(tmp_path, lookup):
    compliance = OSINTCompliance(log_dir=str(tmp_path), config={"osint": {"general_osint_limit": 1}})
    compliance.accept_terms()
    query = "email:reader@example.org " + lookup
    parsed = OSINTQueryParser().parse(query)
    buckets = OSINTFlow._osint_query_types(parsed)
    assert compliance.check_query(query, query_type=buckets)[0]
    assert not compliance.check_query(query, query_type=buckets)[0]
    remaining = compliance.get_usage_stats()["remaining_limits"]
    assert remaining["general_osint"] == 0
    assert remaining["email_search"] == compliance.rate_limits["email_search"] - 1


def test_exit_unloads_short_lived_clients_once_per_model(monkeypatch):
    monkeypatch.setattr(llm_client, "_pending_unloads", {})
    post = Mock()
    post.return_value.json.return_value = {"done": True}
    monkeypatch.setattr(llm_client.requests.Session, "post", post)
    for _ in range(2):
        client = OllamaClient(unload_on_exit=True)
        client._post("generate", {"model": client.model, "prompt": "hello"})
        del client
    gc.collect()
    post.reset_mock()
    llm_client._unload_models_at_exit()
    llm_client._unload_models_at_exit()
    assert post.call_count == 1
    assert post.call_args.kwargs["json"]["keep_alive"] == 0


@pytest.mark.parametrize(("keep_alive", "unload_on_exit"), [(-1, True), (None, True), ("10m", False)])
def test_latest_model_use_replaces_exit_policy(monkeypatch, keep_alive, unload_on_exit):
    monkeypatch.setattr(llm_client, "_pending_unloads", {})
    post = Mock()
    post.return_value.json.return_value = {"done": True}
    monkeypatch.setattr(llm_client.requests.Session, "post", post)
    for client in (
        OllamaClient(model="other", unload_on_exit=True),
        OllamaClient(unload_on_exit=True),
        OllamaClient(keep_alive=keep_alive, unload_on_exit=unload_on_exit),
    ):
        client._post("generate", {"model": client.model})
    post.reset_mock()
    llm_client._unload_models_at_exit()
    post.assert_called_once()
    assert post.call_args.kwargs["json"] == {"model": "other", "keep_alive": 0}


def test_registered_plugin_manager_factory_provides_singleton(monkeypatch):
    from core.registry import GlobalRegistry

    monkeypatch.setattr(GlobalRegistry, "_factories", GlobalRegistry._factories.copy())
    monkeypatch.setattr(GlobalRegistry, "_delegated", GlobalRegistry._delegated.copy())
    monkeypatch.setattr(GlobalRegistry, "_instances", {})
    GlobalRegistry.register_factory("plugin_manager", object)
    manager = GlobalRegistry.get("plugin_manager")
    assert GlobalRegistry.get("plugin_manager") is manager
    assert GlobalRegistry.has("plugin_manager")
    GlobalRegistry.clear("plugin_manager")
    assert GlobalRegistry.get("plugin_manager") is not manager


@pytest.mark.parametrize("name", ["local_web_search", "local_wiki", "local_rag"])
def test_missing_plugin_never_dispatches_builtin(monkeypatch, name):
    from core.agent.tools_flow import ToolsFlow

    flow = ToolsFlow(Mock())
    monkeypatch.setattr(flow, "_plugin_tools", lambda: [])
    for method in ("execute_web_search", "execute_wiki_search", "execute_rag_search"):
        monkeypatch.setattr(flow, method, Mock(side_effect=AssertionError("unexpected built-in")))
    assert flow.execute_selected_tool(name, "query", "query") == ""


async def test_patch_keep_alive_across_supported_types(tmp_path, monkeypatch):
    import json

    from fastapi import HTTPException

    from api.models import ConfigUpdateRequest
    from api.routers import config as router

    monkeypatch.chdir(tmp_path)
    settings = {"llm": {"keep_alive": "10m"}}
    path = tmp_path / "config.json"
    path.write_text(json.dumps(settings))
    monkeypatch.setattr(router, "config", settings)
    monkeypatch.setattr(router.app_config, "CONFIG_LOADED_FROM_FILE", True)
    for value in (0, -1, None, "30s"):
        await router.update_config(ConfigUpdateRequest(category="llm", key="keep_alive", value=value))
        assert json.loads(path.read_text()) == settings == {"llm": {"keep_alive": value}}
    for invalid in (False, 1.5, []):
        with pytest.raises(HTTPException) as error:
            await router.update_config(ConfigUpdateRequest(category="llm", key="keep_alive", value=invalid))
        assert error.value.status_code == 400
        assert json.loads(path.read_text()) == settings == {"llm": {"keep_alive": "30s"}}


@pytest.mark.parametrize("nested", [True, False])
async def test_llm_health_uses_configured_model(tmp_path, nested):
    import json

    from core.health.component_checker import ComponentHealthChecker, HealthStatus

    settings = {"model": "health-test-model", "base_url": "http://127.0.0.1:11434"}
    (tmp_path / "config.json").write_text(json.dumps({"llm": settings} if nested else settings))
    result = await ComponentHealthChecker(tmp_path)._check_llm_client()
    assert result.status == HealthStatus.HEALTHY
    assert result.details == {"model": "health-test-model"}
