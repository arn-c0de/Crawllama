"""Validity and storage bounds for numbered follow-up pages."""

from types import SimpleNamespace

import pytest

from core.agent.context_builder import ContextBuilder
from core.agent.result_flow import ResultFlow
from core.agent.session import SessionManager
from core.agent.session_restore import restore_session
from utils.content_sanitizer import EXTERNAL_CONTENT_END, EXTERNAL_CONTENT_START

_URL = "https://example.org/?token=hidden"
_RESULTS = [{"url": _URL}, {"url": "https://b.example/"}]


@pytest.fixture
def agent(tmp_path):
    session = SessionManager(tmp_path / "session.json", MAX_CACHED_PAGES=1)
    session.set_search_results([row.copy() for row in _RESULTS], "test")
    return SimpleNamespace(
        session=session,
        max_storage_chars=80,
        context_builder=SimpleNamespace(prepare_page_content_for_analysis=lambda body, **kw: (
            f"{EXTERNAL_CONTENT_START}\n{body}\n{EXTERNAL_CONTENT_END}"
        )),
    )


@pytest.mark.parametrize("bad_page", [
    {"content": "other", "url": "https://wrong.example/"},
    {"content": " "},
    {"content": []},
    {"content": EXTERNAL_CONTENT_START + "truncated"},
    {"content": EXTERNAL_CONTENT_START + EXTERNAL_CONTENT_END},
    {"content": "ok", "title": 42},
    None,
])
def test_bad_cache_entries_excluded_from_context_and_restore(agent, bad_page):
    valid = {"content": "second", "url": "https://b.example/"}
    pages = {1: bad_page, 2: valid, 3: valid, "bad key": valid}
    agent.session.loaded_pages_cache = pages
    sections = ContextBuilder(agent)._loaded_pages_context_sections()
    assert [s["label"] for s in sections] == ["Loaded page [2]"]
    restored = restore_session({
        "last_search_results": _RESULTS,
        "loaded_pages_cache": {str(n): page for n, page in pages.items()},
    }, max_history=5, max_pages=3)
    assert restored.loaded_pages_cache == {2: valid}


def test_trims_at_write_and_keeps_wrappers_and_redaction(agent, monkeypatch):
    monkeypatch.setattr("tools.page_reader.read_page", lambda *a, **kw: "x" * 1000)
    flow = ResultFlow(agent)
    agent.session.loaded_pages_cache[2] = {"content": "old", "cached_at": None}
    loaded = flow._load_one_result_page(1)
    assert loaded["ok"] and len(loaded["content"]) > agent.max_storage_chars
    assert list(agent.session.loaded_pages_cache) == [1]
    page = agent.session.loaded_pages_cache[1]
    assert page["content"].startswith(EXTERNAL_CONTENT_START)
    assert page["content"].endswith(EXTERNAL_CONTENT_END)
    assert len(page["content"]) == agent.max_storage_chars
    assert "hidden" not in page["url"]
    assert ContextBuilder(agent)._loaded_pages_context_sections()


@pytest.mark.parametrize("limit", [0, -1, 5])
def test_tiny_storage_limits_skip_cache_only(agent, monkeypatch, limit):
    monkeypatch.setattr("tools.page_reader.read_page", lambda *a, **kw: "body")
    agent.max_storage_chars = limit
    content, error = ResultFlow(agent)._load_and_cache_result_page(1, _URL, "title")
    assert error is None and "body" in content
    assert not agent.session.loaded_pages_cache


@pytest.mark.parametrize("raw", [" ", [], None])
def test_invalid_page_read_does_not_count_as_success(agent, monkeypatch, raw):
    monkeypatch.setattr("tools.page_reader.read_page", lambda *a, **kw: raw)
    assert not ResultFlow(agent)._load_one_result_page(1)["ok"]
    assert not agent.session.loaded_pages_cache


@pytest.mark.parametrize("replace", [False, True])
def test_search_changed_during_read(agent, monkeypatch, replace):
    def read_page(*args, **kwargs):
        if replace:
            agent.session.set_search_results(_RESULTS, "next")
        else:
            agent.session.last_search_results[0]["url"] = "https://new.example/"
        return "obsolete"

    monkeypatch.setattr("tools.page_reader.read_page", read_page)
    assert not ResultFlow(agent)._load_one_result_page(1)["ok"]
    assert not agent.session.loaded_pages_cache
