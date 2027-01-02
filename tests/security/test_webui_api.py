"""Chats, settings and roles of the web UI's API, with access control enforced."""
import json
import threading
import time
import uuid
from types import SimpleNamespace
from unittest.mock import Mock
from urllib.parse import quote

import pytest
from anyio.from_thread import start_blocking_portal
from fastapi.testclient import TestClient

from api import agent_reload, app_config, dependencies, runtime
from api.routers import webui
from api.sessions import PrincipalSessions
from api.webui_settings import validated
from app import API_KEY, _grant_bootstrap_admin_role, app
from core import telemetry
from core.agent.session import SessionManager
from core.api_key_manager import get_api_key_manager
from core.memory_store import MemoryStore
from core.rbac_manager import Role

ORIGIN = {"Origin": "http://localhost:3000"}


class FakeAgent:
    """Answers with the questions its current session has seen."""

    config: dict = {}
    last_query_cached = False

    def __init__(self, tmp_path):
        self.session = SessionManager(session_file=tmp_path / "default.json")
        self.hold = None
        self.entered = threading.Event()

    def query(self, text):
        self.entered.set()
        if self.hold:
            self.hold.wait(10)
        if text == "explode":
            raise RuntimeError("secret detail")
        self.session.record_history(text, f"answer to {text}", context_limit=1000)
        self.session.save()
        return f"seen: {[entry['query'] for entry in self.session.conversation_history]}"


class Caller:
    def __init__(self, client, key):
        self.client, self.key = client, key
        response = client.post("/csrf-token", headers=self.headers())
        assert response.status_code == 200, response.text
        self.token = response.json()["csrf_token"]

    def headers(self):
        return {"X-API-Key": self.key, **ORIGIN}

    def __call__(self, method, path, body=None, *, csrf=True):
        headers = self.headers() | ({"X-CSRF-Token": self.token} if csrf and method != "GET" else {})
        return self.client.request(method, path, headers=headers, json=body)

    def chat(self):
        return self("POST", "/chats").json()["id"]

    def ask(self, chat_id, text, **fields):
        response = self("POST", f"/chats/{chat_id}/messages", {"text": text, **fields})
        assert response.status_code == 200, response.text
        return [json.loads(line) for line in response.text.splitlines() if line]


@pytest.fixture
def client(tmp_path, monkeypatch):
    def route(agent, _processor, text, **_options):
        telemetry.emit("tool.started", **{"gen_ai.tool.name": "web_search"})
        return {
            "answer": agent.query(text), "confidence": 0.9, "metadata": {"attempts": 1},
            "strategy": {"complexity": "low", "agent_type": "SearchAgent", "reasoning": ["test"]},
        }

    monkeypatch.setattr("api.chat_runs.route_query", route)
    monkeypatch.setattr("api.chat_runs.session_checkpoint", lambda agent: agent.session.save)
    monkeypatch.setattr(dependencies, "request_counts", {})
    monkeypatch.setattr(dependencies, "auth_failure_counts", {})
    monkeypatch.setattr(get_api_key_manager(), "storage_file", tmp_path / "api_keys.json")
    monkeypatch.setattr(runtime, "agent", FakeAgent(tmp_path))
    monkeypatch.setattr(runtime, "sessions", PrincipalSessions(base_dir=tmp_path / "sessions"))
    monkeypatch.setattr(runtime, "memory_store", MemoryStore(str(tmp_path / "memory.json")))
    dependencies.request_counts.clear()  # all tests share the bootstrap key's quota
    _grant_bootstrap_admin_role()
    client = TestClient(app)
    # One event loop for all requests, as in the server. Otherwise a stop cannot wake the answer it ends.
    with start_blocking_portal() as client.portal:
        yield client


@pytest.fixture
def admin(client):
    return Caller(client, API_KEY)


@pytest.fixture
def caller(client, admin):
    def issue(role=Role.USER):
        owner = f"web-{uuid.uuid4().hex}"
        response = admin("POST", "/admin/api-keys/generate", {"user_id": owner})
        assert response.status_code == 200, response.text
        key = response.json()["api_key"]
        response = admin("POST", "/admin/roles/assign", {"api_key_to_manage": key, "role": role.value})
        assert response.status_code == 200, response.text
        return Caller(client, key)
    return issue


def test_chats_keep_separate_contexts(caller):
    user = caller()
    first, second = user.chat(), user.chat()
    events = user.ask(first, "one")
    assert [event["type"] for event in events] == ["user", "step", "step", "done"]
    assert events[2]["name"] == "web_search"
    assert user.ask(second, "two")[-1]["message"]["content"] == "seen: ['two']"
    assert user.ask(first, "three")[-1]["message"]["content"] == "seen: ['one', 'three']"
    saved = user("GET", f"/chats/{first}").json()
    assert [message["content"] for message in saved["messages"]] == ["one", "seen: ['one']", "three", "seen: ['one', 'three']"]
    assert saved["title"] == "one"
    assert saved["running"] is False


def test_replacing_a_question_drops_the_later_turns_from_the_context(caller):
    user = caller()
    chat = user.chat()
    user.ask(chat, "one")
    second = user.ask(chat, "two")[0]["message"]["id"]
    user.ask(chat, "three")
    assert user.ask(chat, "changed", replace_from=second)[-1]["message"]["content"] == "seen: ['one', 'changed']"
    assert len(user("GET", f"/chats/{chat}").json()["messages"]) == 4


def test_a_chat_is_invisible_to_other_principals(caller):
    alice, bob = caller(), caller()
    chat = alice.chat()
    answer = alice.ask(chat, "private")[-1]["message"]["id"]
    for method, path, body in [
        ("GET", f"/chats/{chat}", None), ("PATCH", f"/chats/{chat}", {"title": "x"}), ("DELETE", f"/chats/{chat}", None),
        ("POST", f"/chats/{chat}/clear", None), ("POST", f"/chats/{chat}/messages", {"text": "x"}),
        ("GET", f"/chats/{chat}/context", None), ("GET", f"/chats/{chat}/events", None),
        ("GET", f"/chats/{chat}/messages/{answer}/report", None),
    ]:
        if path.endswith(("/context", "/clear")):
            runtime.agent.context_manager = None
        assert bob(method, path, body).status_code == 404, (method, path)
    assert bob("GET", "/chats").json() == {"chats": []}
    assert bob("DELETE", "/chats").json() == {"deleted": 0}
    assert len(alice("GET", "/chats").json()["chats"]) == 1


@pytest.mark.parametrize("chat_id", ["..%2F..%2Fx", "x" * 32, "A" * 32, "0" * 31])
def test_only_generated_chat_ids_reach_the_file_system(caller, chat_id):
    assert caller()("GET", f"/chats/{chat_id}").status_code == 404


def test_search_finds_own_message_texts_literally(caller):
    alice, bob = caller(), caller()
    chat = alice.chat()
    alice.ask(chat, "Costs are 50% (net) for the\nGreen Llama project")
    alice.ask(alice.chat(), "other")

    def search(who, text):
        return who("GET", f"/chats/search?q={quote(text)}").json()["results"]

    assert [hit["id"] for hit in search(alice, "the green LLAMA")] == [chat]
    assert "50% (net)" in search(alice, "50% (net)")[0]["snippet"]
    assert search(alice, ".*") == []
    assert search(bob, "Green") == []
    assert alice("GET", "/chats/search?q=x").status_code == 422


def test_rename_pin_and_delete(caller):
    user = caller()
    chat = user.chat()
    changed = user("PATCH", f"/chats/{chat}", {"title": "  My\n title ", "pinned": True}).json()
    assert (changed["title"], changed["pinned"]) == ("My title", True)
    assert user("PATCH", f"/chats/{chat}", {"title": " "}).status_code == 422
    assert user("DELETE", f"/chats/{chat}").status_code == 200
    assert user("GET", f"/chats/{chat}").status_code == 404


def test_failed_answers_are_saved_without_internal_details(caller):
    user = caller()
    chat = user.chat()
    events = user.ask(chat, "explode")
    assert events[-1]["message"]["error"] in {"failed", "llm_unavailable", "model_missing"}
    assert "secret detail" not in json.dumps(events)


def test_stop_saves_a_cancelled_answer(caller):
    user = caller()
    chat = user.chat()
    agent = runtime.agent
    agent.hold = threading.Event()
    events = []
    worker = threading.Thread(target=lambda: events.extend(user.ask(chat, "slow")))
    worker.start()
    try:
        assert agent.entered.wait(10)
        assert user("POST", f"/chats/{chat}/messages", {"text": "again"}).status_code == 409
        assert user("DELETE", f"/chats/{chat}").status_code == 409
        assert user("GET", "/chats").json()["chats"][0]["running"] is True
        assert user("POST", f"/chats/{chat}/stop").json() == {"stopping": True}
    finally:
        agent.hold.set()
        worker.join(10)
    assert events[-1]["message"]["error"] == "cancelled"
    assert user("GET", f"/chats/{chat}").json()["messages"][-1]["error"] == "cancelled"


@pytest.mark.parametrize("stop", [False, True])
def test_a_question_waits_while_another_chat_is_answered(caller, stop):
    user = caller()
    first, second, idle = user.chat(), user.chat(), user.chat()
    agent = runtime.agent
    agent.hold = threading.Event()
    events = {first: [], second: []}
    workers = [threading.Thread(target=lambda chat=chat: events[chat].extend(user.ask(chat, "hello")))
               for chat in (first, second)]
    workers[0].start()
    try:
        assert agent.entered.wait(10)
        workers[1].start()
        deadline = time.monotonic() + 10
        while not (messages := user("GET", f"/chats/{second}").json()["messages"]) and time.monotonic() < deadline:
            time.sleep(0.02)
        assert [message["content"] for message in messages] == ["hello"]
        assert user("DELETE", f"/chats/{second}").status_code == 409
        assert user("GET", "/webui/system").json()["uptime"] >= 0  # must not wait for the answer
        assert user("DELETE", f"/chats/{idle}").status_code == 200
        if stop:
            assert user("POST", f"/chats/{second}/stop").json() == {"stopping": True}
            workers[1].join(10)
            assert events[second][-1]["message"]["error"] == "cancelled"
    finally:
        agent.hold.set()
        for worker in workers:
            if worker.ident:
                worker.join(10)
    assert events[first][-1]["message"]["content"] == "seen: ['hello']"
    if not stop:
        assert events[second][-1]["message"]["content"] == "seen: ['hello']"


def test_report_export(caller):
    user = caller()
    chat = user.chat()
    answer = user.ask(chat, "one")[-1]["message"]["id"]
    for kind in ("md", "txt"):
        report = user("GET", f"/chats/{chat}/messages/{answer}/report?format={kind}").json()
        assert report["filename"].endswith(f".{kind}")
        assert "seen: ['one']" in report["content"]


def test_roles_and_csrf(caller, admin):
    reader, user = caller(Role.READ_ONLY), caller()
    assert reader("GET", "/webui/state").json()["can_write"] is False
    assert reader("POST", "/chats").status_code == 403
    assert user("POST", "/chats", csrf=False).status_code == 403
    for method, path, body in [
        ("GET", "/webui/settings", None), ("GET", "/webui/models", None), ("POST", "/webui/restart", None),
        ("PUT", "/webui/settings", {"changes": {"rag": {"top_k": 3}}}), ("POST", "/webui/model", {"model": "x"}),
        ("POST", "/webui/plugin-command", {"name": "x"}), ("POST", "/webui/osint-terms/accept", None),
    ]:
        assert user(method, path, body).status_code == 403, path
    assert admin("GET", "/webui/state").json()["is_admin"] is True


def test_plugin_command_checks_its_arguments_before_the_call(admin, monkeypatch):
    called = []
    commands = {"greet": lambda name: called.append(name) or f"hello {name}", "biggest": max}
    monkeypatch.setattr(webui, "get_plugin_manager", lambda: SimpleNamespace(get_all_commands=lambda: commands))

    def run(name, arguments=""):
        return admin("POST", "/webui/plugin-command", {"name": name, "arguments": arguments})

    assert run("greet", '"Ada Lovelace"').json() == {"output": "hello Ada Lovelace"}
    for arguments, detail in [("a b", "Wrong arguments for this command"),
                              ('"unfinished', "Unbalanced quotes in the arguments")]:
        response = run("greet", arguments)
        assert (response.status_code, response.json()["detail"]) == (400, detail)
    assert called == ["Ada Lovelace"]
    # A builtin has no signature to check against: it is simply called.
    assert run("biggest", "2 10").json() == {"output": "2"}
    assert run("missing").status_code == 404


@pytest.fixture
def config_file(tmp_path, monkeypatch):
    path = tmp_path / "config.json"
    content = {"llm": {"provider": "ollama", "model": "llama3.1:8b", "temperature": 0.7}, "rag": {"top_k": 3}}
    path.write_text(json.dumps(content))
    before = dict(app_config.config)
    monkeypatch.setattr(agent_reload, "CONFIG_PATH", str(path))
    monkeypatch.setattr(app_config, "CONFIG_LOADED_FROM_FILE", True)
    app_config.config.clear()
    app_config.config.update(json.loads(json.dumps(content)))
    yield path
    app_config.config.clear()
    app_config.config.update(before)


def test_settings_are_saved_and_checked(admin, config_file, monkeypatch):
    monkeypatch.setattr(agent_reload, "restart_agents", lambda: app_config.config.update(json.loads(config_file.read_text())))
    assert admin("PUT", "/webui/settings", {"changes": {"rag": {"top_k": 5}}, "restart": False}).status_code == 200
    assert json.loads(config_file.read_text())["rag"]["top_k"] == 5
    for value in (False, None):
        assert admin("PUT", "/webui/settings", {"changes": {"llm": {"think": value}}, "restart": True}).status_code == 200
        assert json.loads(config_file.read_text())["llm"]["think"] is value
    before = config_file.read_text()
    for changes in [
        {"llm": {"think": "no"}},
        {"rag": {"top_k": 0}}, {"rag": {"top_k": True}}, {"llm": {"base_url": "http://evil.example"}},
        {"llm": {"temperature": 9}}, {"plugins": {"x": 1}}, {"llm": {"provider": "openai"}},
        {"llm": {"temperature": 10**400}}, {"rag": {"top_k": 10**400}}, {"rag": {}},
    ]:
        assert admin("PUT", "/webui/settings", {"changes": changes}).status_code == 400, changes
    assert config_file.read_text() == before


def test_settings_that_break_the_agent_are_rolled_back(admin, config_file, monkeypatch):
    before = json.loads(config_file.read_text())
    agent = runtime.agent
    monkeypatch.setattr(agent_reload, "_build_agents", lambda: (_ for _ in ()).throw(RuntimeError("no model")))
    response = admin("PUT", "/webui/settings", {"changes": {"llm": {"temperature": 0.2}}})
    assert response.status_code == 422
    assert json.loads(config_file.read_text()) == before
    assert app_config.config["llm"]["temperature"] == 0.7
    assert runtime.agent is agent


def test_failed_settings_restart_preserves_a_concurrent_host_edit(admin, config_file, monkeypatch):
    def fail_with_host_edit():
        updated = json.loads(config_file.read_text())
        updated["ui"] = {"show_adaptive_report": False}
        config_file.write_text(json.dumps(updated))
        raise RuntimeError("no model")

    monkeypatch.setattr(agent_reload, "_build_agents", fail_with_host_edit)
    agent = runtime.agent
    response = admin("PUT", "/webui/settings", {"changes": {"llm": {"temperature": 0.2}}})

    assert response.status_code == 409
    assert json.loads(config_file.read_text())["ui"] == {"show_adaptive_report": False}
    assert app_config.config["llm"]["temperature"] == 0.7
    assert runtime.agent is agent


def test_settings_refuse_to_apply_model_for_a_stale_provider(admin, config_file):
    host_config = json.loads(config_file.read_text())
    host_config["llm"]["provider"] = "openai"
    config_file.write_text(json.dumps(host_config))
    response = admin("PUT", "/webui/settings", {"changes": {"llm": {"model": "qwen3:4b"}}})

    assert response.status_code == 409
    assert json.loads(config_file.read_text()) == host_config


def test_context_window_is_automatic_or_large_enough():
    def check(value):
        return validated({"llm": {"context_window": value}}, {"llm": {"provider": "ollama"}})["llm"]["context_window"]

    assert [check(value) for value in (0, 2048, 16384)] == [0, 2048, 16384]
    for value in (-1, 100, 16384.5):
        with pytest.raises(ValueError, match="Context window"):
            check(value)


def test_read_only_deployments_refuse_settings(admin, config_file, monkeypatch):
    monkeypatch.setenv("CRAWLLAMA_CONFIG_READ_ONLY", "true")
    assert admin("PUT", "/webui/settings", {"changes": {"rag": {"top_k": 5}}}).status_code == 403
    assert admin("GET", "/webui/settings").json()["editable"] is False


def test_model_list_hides_embedding_models(admin, config_file, monkeypatch):
    monkeypatch.setattr(webui, "fetch_local_ollama_models", lambda _config: (["llama3.1:8b", "nomic-embed-text:latest"], None))
    assert admin("GET", "/webui/models").json()["installed"] == ["llama3.1:8b"]
    assert admin("POST", "/webui/model", {"model": "missing:1b"}).status_code == 400


def test_model_unload_resolves_live_agent_after_restart(admin, config_file, monkeypatch):
    retired = Mock(return_value=True)
    live = Mock(return_value=True)
    monkeypatch.setattr(runtime.agent, "llm", SimpleNamespace(unload=retired), raising=False)

    async def queued(operation, *args, **kwargs):
        monkeypatch.setattr(runtime, "agent", SimpleNamespace(llm=SimpleNamespace(unload=live)))
        return operation(*args, **kwargs)

    monkeypatch.setattr(runtime, "run_agent_operation", queued)
    assert admin("POST", "/webui/model/unload").status_code == 200
    retired.assert_not_called()
    live.assert_called_once_with()
