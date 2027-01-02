"""Documents added in the web UI: passages, index maintenance and API."""
import hashlib
import re
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import Barrier
from types import SimpleNamespace
from unittest.mock import Mock

import numpy as np
import pytest
from fastapi.testclient import TestClient

from api import dependencies, runtime
from api.chat_runs import _passages
from app import app
from cli.commands import get_command_names
from core.agent.agent import SearchAgent
from core.agent.constants import mentions_local_documents
from core.agent.routing import route_query
from core.agent.tools_flow import ToolsFlow
from core.plugins import get_plugin_manager
from tools.documents import IndexFull, UploadPart, collect_passages, note_passages, split_text
from tools.rag import RAGManager
from tools.rag_search import EMBEDDING_ERROR, INDEX_ERROR, EmbeddingUnavailable
from tools.tool_registry import ToolRegistry

STATIC = Path(__file__).parents[2] / "static" / "js"


def encode(texts):
    return [np.frombuffer(hashlib.sha256(text.encode()).digest(), dtype=np.uint8).astype(float) for text in texts]


@pytest.fixture
def manager(tmp_path):
    return RAGManager(str(tmp_path / "index"), embedding_function=encode)


@pytest.mark.parametrize("separator", [" ", "", ". ", "\n\n"])
def test_passages_cover_the_text_within_the_limit(separator):
    text = separator.join(f"w{number}" for number in range(900))
    passages = split_text(text, 800, 100)
    assert len(passages) > 1
    assert all(0 < len(passage) <= 800 for passage in passages)
    position = 0
    for passage in passages:
        found = text.find(passage, max(0, position - 800))
        assert found >= 0 and not text[position:found].strip()
        position = max(position, found + len(passage))
    assert not text[position:].strip()


def test_blank_text_has_no_passages():
    assert split_text(" \n ") == []


def test_sources_with_equal_passages_are_removed_independently(manager):
    for name in ("one.txt", "two.txt"):
        manager.collection.upload_part(UploadPart(name, "owner", "same text", 0, 1, None), max_passages=100)
    manager.add_documents(["by a script"])
    assert {source["name"] for source in manager.list_sources()} == {"one.txt", "two.txt", "unknown"}
    assert manager.remove_source("one.txt") == 1
    assert manager.search("same text")[0]["metadata"]["source"] == "two.txt"
    assert manager.remove_source("unknown") == 1


@pytest.fixture
def client(manager, monkeypatch):
    monkeypatch.setenv("CRAWLLAMA_DEV_MODE", "true")
    dependencies.request_counts.clear()
    monkeypatch.setattr(runtime, "agent", SimpleNamespace(
        tool_registry=SimpleNamespace(rag_manager=manager), cache=Mock(),
    ))
    return TestClient(app, base_url="http://127.0.0.1", client=("127.0.0.1", 50000))


def send(client, name, text, **fields):
    return client.post("/documents", json={"name": name, "text": text, **fields})


def test_a_new_version_replaces_the_old_one_only_when_complete(client, manager):
    assert send(client, "notes.md", "old").status_code == 200
    upload = send(client, "notes.md", "new one", part=0, parts=2).json()["upload"]
    assert {hit["text"] for hit in manager.search("old")} == {"old"}
    assert client.get("/documents").json()["documents"][0]["passages"] == 1
    assert send(client, "notes.md", "new two", part=1, parts=2, upload=upload).status_code == 200
    assert {hit["text"] for hit in manager.search("old")} == {"new one", "new two"}
    (entry,) = client.get("/documents").json()["documents"]
    assert (entry["name"], entry["passages"], entry["characters"]) == ("notes.md", 2, 14)
    assert client.request("DELETE", "/documents", json={"name": "notes.md"}).json() == {"removed": 2}
    assert client.request("DELETE", "/documents", json={"name": "notes.md"}).status_code == 404


def test_an_aborted_upload_keeps_the_earlier_version(client, manager):
    send(client, "notes.md", "old")
    upload = send(client, "notes.md", "new", part=0, parts=2).json()["upload"]
    assert client.request("DELETE", "/documents", json={"name": "notes.md", "upload": upload}).json() == {"removed": 1}
    assert [hit["text"] for hit in manager.search("old")] == ["old"]


@pytest.mark.parametrize("fields", [{"part": 2, "parts": 2}, {"part": 1, "parts": 2}, {"upload": "../x"}, {"parts": 1000}])
def test_invalid_parts_are_rejected(client, fields):
    assert send(client, "a.txt", "text", **fields).status_code == 422


def test_a_failed_index_is_reported(client, manager, monkeypatch):
    def failed(*args, **kwargs):
        raise OSError("storage unavailable")

    monkeypatch.setattr(manager.collection, "_encode", failed)
    assert send(client, "a.txt", "text").status_code == 503
    monkeypatch.setattr(runtime.agent.tool_registry, "rag_manager", None)
    assert client.get("/documents").status_code == 409


def test_an_upload_names_the_embedding_model_as_the_cause(client, manager, monkeypatch):
    monkeypatch.setattr(manager.collection, "_encoder", Mock(side_effect=EmbeddingUnavailable("private detail")))
    response = send(client, "a.txt", "text")
    assert (response.status_code, response.json()["detail"]) == (503, EMBEDDING_ERROR)


@pytest.mark.parametrize("message", [EMBEDDING_ERROR, INDEX_ERROR])
def test_the_web_ui_translates_search_failures(message):
    for name in ("answers.js", "i18n.js"):
        assert f"'{message}'" in (STATIC / name).read_text(encoding="utf-8")


def test_upload_requires_matching_name_part_count_owner_and_order(client, manager, monkeypatch):
    from api.dependencies import get_principal_id

    send(client, "notes.md", "old")
    upload = send(client, "notes.md", "part zero", parts=3).json()["upload"]
    assert send(client, "notes.md", "part zero", parts=3).json()["upload"] == upload
    assert send(client, "notes.md", "skipped one", part=2, parts=3, upload=upload).status_code == 409
    assert send(client, "notes.md", "wrong count", part=1, parts=2, upload=upload).status_code == 409
    assert send(client, "other.md", "wrong name", part=1, parts=3, upload=upload).status_code == 409
    assert send(client, "notes.md", "competing upload", parts=3).status_code == 409
    monkeypatch.setitem(app.dependency_overrides, get_principal_id, lambda: "other admin")
    assert send(client, "notes.md", "crossed owners", part=1, parts=3, upload=upload).status_code == 409
    assert client.request("DELETE", "/documents", json={"name": "notes.md", "upload": upload}).json() == {"removed": 0}
    monkeypatch.delitem(app.dependency_overrides, get_principal_id)
    assert [hit["text"] for hit in manager.search("old")] == ["old"]
    assert send(client, "notes.md", "part one", part=1, parts=3, upload=upload).status_code == 200
    assert send(client, "notes.md", "changed one", part=1, parts=3, upload=upload).status_code == 409
    assert send(client, "notes.md", "part two", part=2, parts=3, upload=upload).status_code == 200
    assert send(client, "notes.md", "part two", part=2, parts=3, upload=upload).status_code == 200
    assert client.request("DELETE", "/documents", json={"name": "notes.md", "upload": upload}).json() == {"removed": 0}
    assert {hit["text"] for hit in manager.search("old")} == {"part zero", "part one", "part two"}


def test_publication_failure_rolls_back_and_allows_last_part_retry(client, manager, monkeypatch):
    send(client, "notes.md", "old")
    upload = send(client, "notes.md", "new first", parts=2).json()["upload"]
    publish = manager.collection._publish_upload

    def fail_after_publish(*args):
        publish(*args)
        raise OSError("simulated write failure")

    with monkeypatch.context() as failure:
        failure.setattr(manager.collection, "_publish_upload", fail_after_publish)
        assert send(client, "notes.md", "new last", part=1, parts=2, upload=upload).status_code == 503
    assert [hit["text"] for hit in manager.search("old")] == ["old"]
    assert send(client, "notes.md", "new last", part=1, parts=2, upload=upload).status_code == 200
    assert {hit["text"] for hit in manager.search("old")} == {"new first", "new last"}


def test_quota_counts_staged_passages_and_empty_upload_keeps_document(client, manager, monkeypatch):
    monkeypatch.setattr("api.routers.documents.MAX_PASSAGES", 2)
    assert send(client, "notes.md", "old").status_code == 200
    assert send(client, "notes.md", " \n ").status_code == 422
    upload = send(client, "notes.md", "one", parts=2).json()["upload"]
    assert send(client, "other.md", "quota exceeded").status_code == 507
    assert send(client, "notes.md", "two", part=1, parts=2, upload=upload).status_code == 507
    assert [hit["text"] for hit in manager.search("old")] == ["old"]


def test_concurrent_uploads_cannot_exceed_space_remaining(manager, monkeypatch):
    barrier = Barrier(2, timeout=5)

    def encode_together(texts):
        barrier.wait()
        return encode(texts)

    monkeypatch.setattr(manager.collection, "_encoder", encode_together)
    with ThreadPoolExecutor(max_workers=2) as pool:
        uploads = [pool.submit(
            manager.collection.upload_part, UploadPart(name, "owner", name, 0, 1, None), max_passages=1,
        ) for name in ("first", "second")]
    assert sum(job.exception() is None for job in uploads) == 1
    assert sum(isinstance(job.exception(), IndexFull) for job in uploads) == 1
    assert manager.collection.count() == 1


def test_answers_using_document_passages_are_not_cached(monkeypatch):
    def dispatch(*args):
        note_passages([{"text": "document content"}])
        return "answer based on a document"

    agent = SimpleNamespace(
        _cache_policy=lambda *args: (True, "answer-cache-key"),
        _dispatch_query=dispatch,
        cache=object(),
        session=SimpleNamespace(last_search_results=[]),
        _record_query_result=Mock(),
    )
    monkeypatch.setattr("core.agent.agent.read_answer", lambda *args: None)
    with collect_passages() as passages:
        assert SearchAgent._run_query(agent, "When is the meeting?", True, False) == "answer based on a document"
    assert passages == [{"text": "document content"}]
    assert agent._record_query_result.call_args.kwargs["cache_key"] is None


def test_documents_need_the_admin_role(client, monkeypatch):
    monkeypatch.setenv("CRAWLLAMA_DEV_MODE", "false")
    assert client.get("/documents").status_code == 401


@pytest.mark.parametrize("question", ["When is the meeting? (in my documents)", "Wann ist das Treffen? (in meinen Dokumenten)"])
def test_the_web_form_reaches_the_document_search(question):
    # The same wording as in static/js/research.js and its translation.
    suffix = question[question.index("("):]
    assert suffix in (STATIC / "research.js").read_text() + (STATIC / "i18n.js").read_text()
    assert mentions_local_documents(question.lower())


def test_every_cli_command_has_an_action_in_the_web_ui():
    actions = (STATIC / "actions.js").read_text()
    offered = {name for names in re.findall(r"slash: \[([^\]]*)\]", actions) for name in re.findall(r"'([^']+)'", names)}
    missing = set(get_command_names()) - set(get_plugin_manager().get_all_commands()) - offered
    assert not missing


def test_changes_discard_cached_answers(client):
    clear = runtime.agent.cache.clear
    upload = send(client, "a.txt", "one", part=0, parts=2).json()["upload"]
    assert clear.call_count == 0
    send(client, "a.txt", "two", part=1, parts=2, upload=upload)
    assert clear.call_count == 1
    client.request("DELETE", "/documents", json={"name": "a.txt"})
    assert clear.call_count == 2


def test_passages_behind_an_answer_are_collected_per_query(manager):
    manager.collection.upload_part(UploadPart("a.txt", "owner", "the meeting is in May", 0, 1, None), max_passages=100)
    registry = ToolRegistry(config={})
    registry.rag_manager = manager
    registry._rag_search_wrapper("meeting")  # nobody is listening
    with collect_passages() as passages:
        registry._rag_search_wrapper("meeting")
    registry._rag_search_wrapper("meeting")
    assert _passages(passages) == [{"number": 1, "name": "a.txt", "text": "the meeting is in May"}]


@pytest.mark.parametrize(("enable_web", "question", "use_tools"), [
    (True, "When is the meeting? (in my documents)", True),
    (True, "site:example.org in my documents", True),
    (True, "When is the meeting?", False),
    (True, "site:example.org", False),
    (False, "When is the meeting? (in my documents)", False),
])
def test_without_web_only_document_questions_use_a_tool(enable_web, question, use_tools):
    agent = Mock(enable_web=enable_web, query=Mock(return_value="answer"))
    result = route_query(agent, None, question, use_web=False)
    agent.query.assert_called_once_with(question, use_tools=use_tools)
    assert result["strategy"]["use_tools"] is use_tools


def test_answers_from_documents_are_not_cached():
    agent = Mock(enable_web=True, cache=Mock(), spec=SearchAgent)
    agent._uses_session_context.return_value = False
    assert SearchAgent._cache_policy(agent, "When is the meeting? (in my documents)", True, False) == (False, "")


def test_document_answers_use_their_own_prompt():
    agent = Mock(config={})
    agent.context_manager.build_prompt.side_effect = lambda *, system_prompt, **_kwargs: system_prompt
    agent.llm.generate.return_value = "May (a.txt)"
    flow = ToolsFlow(agent)
    flow.execute_rag_search = Mock(return_value="1. [Source: a.txt] May")
    assert flow._query_local_documents("When? (in my documents)") == "May (a.txt)"
    assert "Never write web addresses" in agent.llm.generate.call_args.kwargs["prompt"]
    flow.generate_final_answer("When?", "web results")
    assert "Never write web addresses" not in agent.llm.generate.call_args.kwargs["prompt"]
