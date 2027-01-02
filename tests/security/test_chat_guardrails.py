import asyncio
from concurrent.futures import ThreadPoolExecutor
from threading import Event
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from fastapi import HTTPException
from filelock import FileLock, Timeout
from starlette.requests import ClientDisconnect

from api import chat_runs, chats, middleware, runtime
from api.chats import ChatNotFound, ChatStorageFull, ChatStore, ChatStoreBusy, new_message
from api.models import QueryRequest
from api.routers import chats as chat_router
from api.routers import osint, query, session


@pytest.mark.asyncio
@pytest.mark.parametrize(("per_chat", "per_principal", "maximum", "other_chat"), [
    (1, 4, 4, "chat"),
    (4, 1, 4, "other"),
    (4, 4, 1, "other"),
])
async def test_chat_stream_limits_reject_before_starting_another_run(
    monkeypatch, per_chat, per_principal, maximum, other_chat,
):
    monkeypatch.setattr(chat_router, "_MAX_CHAT_STREAMS", maximum)
    monkeypatch.setattr(chat_router, "_MAX_STREAMS_PER_PRINCIPAL", per_principal)
    monkeypatch.setattr(chat_router, "_MAX_STREAMS_PER_CHAT", per_chat)
    scope = {"type": "http", "asgi": {"spec_version": "2.4"}}
    entered, finish = asyncio.Event(), asyncio.Event()

    async def stream():
        yield "{}\n"
        entered.set()
        await finish.wait()

    async def send(message):
        pass

    start = Mock(return_value=SimpleNamespace(stream=stream))
    running = chat_router._ChatEventsResponse("alice", "chat", start)
    other = chat_router._ChatEventsResponse("alice", other_chat, start)
    task = asyncio.create_task(running(scope, Mock(), send))
    try:
        await asyncio.wait_for(entered.wait(), 2)
        with pytest.raises(HTTPException) as limited:
            await other(scope, Mock(), send)
        assert limited.value.status_code == 429
        assert limited.value.headers["Retry-After"] == "5"
        start.assert_called_once()
    finally:
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
    finish.set()
    await other(scope, Mock(), send)
    assert start.call_count == 2


@pytest.mark.asyncio
async def test_a_blocked_ndjson_write_releases_its_stream_slot(monkeypatch):
    monkeypatch.setattr(middleware, "_CHAT_STREAM_WRITE_TIMEOUT", 0.05)
    scope = {"type": "http", "asgi": {"spec_version": "2.4"}}
    blocked = asyncio.Event()
    received = []

    async def stream():
        yield "{}\n"

    async def send(message):
        received.append(message["type"])
        if message["type"] == "http.response.body":
            await blocked.wait()

    response = chat_router._ChatEventsResponse("alice", "chat", lambda: SimpleNamespace(stream=stream))
    guarded = middleware.ChatStreamWriteDeadlineMiddleware(response)
    with pytest.raises(ClientDisconnect):
        await asyncio.wait_for(guarded(scope, Mock(), send), 2)
    assert received == ["http.response.start", "http.response.body"]
    assert ("alice", "chat") not in chat_router._streams


def test_rejected_chat_edit_preserves_the_original_transcript(tmp_path, monkeypatch):
    store = ChatStore(tmp_path, "alice")
    chat_id = store.create()["id"]
    question = new_message("user", "Original question")
    answer = new_message("assistant", "Original answer")
    store.append(chat_id, question)
    store.append(chat_id, answer)
    before = store.get(chat_id)
    monkeypatch.setattr(chats, "MAX_TRANSCRIPT_BYTES", 1000)

    with pytest.raises(ChatStorageFull):
        store.append_turn(chat_id, new_message("user", "x" * 1000), replace_from=question["id"])

    assert store.get(chat_id) == before


def test_chat_storage_quota_and_cache_namespace_are_principal_scoped(tmp_path, monkeypatch):
    alice = ChatStore(tmp_path, "alice")
    bob = ChatStore(tmp_path, "bob")
    first = alice.create()["id"]
    second = alice.create()["id"]
    alice.append(first, new_message("user", "a" * 180))
    current_size = sum(path.stat().st_size for path in alice.directory.glob("*.json"))
    monkeypatch.setattr(chats, "MAX_PRINCIPAL_TRANSCRIPT_BYTES", current_size + 100)
    with pytest.raises(ChatStorageFull):
        alice.append(second, new_message("user", "b" * 180))
    assert alice.session(first).cache_namespace != alice.session(second).cache_namespace
    bob_chat = bob.create()["id"]
    assert alice.session(first).cache_namespace != bob.session(bob_chat).cache_namespace
    alice.clear_messages(first)
    alice.append(second, new_message("user", "b" * 180))


def test_activity_lease_outlasts_a_borrowing_chat_mutation(tmp_path):
    store = ChatStore(tmp_path, "alice")
    started, finish = Event(), Event()
    independent_lock = FileLock(store.directory / ".answer.lock", timeout=0)

    def answer():
        with store.activity():
            started.set()
            assert finish.wait(5)

    with ThreadPoolExecutor(max_workers=1) as pool:
        worker = pool.submit(answer)
        try:
            assert started.wait(5)
            with store.other_chat_activity():
                finish.set()
                with pytest.raises(TimeoutError):
                    worker.result(timeout=0.2)
                with pytest.raises(Timeout), independent_lock:
                    pytest.fail("The chat activity lock was released during the mutation")
        finally:
            finish.set()
        worker.result(timeout=5)

    with independent_lock:
        assert independent_lock.is_locked


def test_workers_cannot_delete_an_active_chat_or_answer_a_stale_turn(tmp_path):
    first = ChatStore(tmp_path, "alice")
    second = ChatStore(tmp_path, "alice")
    chat_id = first.create()["id"]
    question = new_message("user", "First")
    first.append(chat_id, question)

    with first.activity():
        with pytest.raises(ChatStoreBusy):
            second.delete_all()
        first.require_pending(chat_id, question["id"])

    second.append(chat_id, new_message("user", "Next question"))
    with pytest.raises(ChatStoreBusy):
        first.require_pending(chat_id, question["id"])
    second.delete(chat_id)
    with pytest.raises(ChatNotFound):
        first.require_pending(chat_id, question["id"])


def test_cancelled_replacement_cannot_restore_removed_context(tmp_path):
    store = ChatStore(tmp_path, "alice")
    chat_id = store.create()["id"]
    first = new_message("user", "Keep this")
    original = new_message("user", "Remove this")
    for question in (first, original):
        store.append(chat_id, question)
        store.append(chat_id, new_message("assistant", f"Answer to {question['content']}"))
    session = store.session(chat_id)
    session.record_history("Keep this", "Answer to Keep this", context_limit=1000)
    session.record_history("Remove this", "Answer to Remove this", context_limit=1000)
    assert session.save()

    store.append_turn(chat_id, new_message("user", "Replacement"), replace_from=original["id"])
    store.append(chat_id, new_message("assistant", "", error="cancelled"))
    reopened = ChatStore(tmp_path, "alice")
    with reopened.activity():
        context = reopened.session(chat_id, persist_rebuild=True)
    expected = [{"query": "Keep this", "response": "Answer to Keep this"}]
    assert context.conversation_history == expected
    assert reopened.session(chat_id).conversation_history == expected


@pytest.mark.asyncio
async def test_chat_admission_and_destructive_operations_are_bounded(tmp_path, monkeypatch):
    monkeypatch.setattr(chat_runs, "MAX_ACTIVE_RUNS", 2)
    monkeypatch.setattr(chat_runs, "MAX_ACTIVE_RUNS_PER_PRINCIPAL", 1)
    release = asyncio.Event()
    entered = asyncio.Event()

    async def hold(*args, **kwargs):
        entered.set()
        await release.wait()

    monkeypatch.setattr(runtime, "run_agent_operation", hold)
    alice = ChatStore(tmp_path, "alice")
    bob = ChatStore(tmp_path, "bob")
    alice_first, alice_second = alice.create()["id"], alice.create()["id"]
    bob_first = bob.create()["id"]
    first = chat_runs.start_run(alice, "alice", alice_first, "one", "auto", None)
    second = None
    try:
        await entered.wait()
        with pytest.raises(chat_runs.ChatBusy):
            await chat_runs.run_chat_mutation("alice", None, lambda: asyncio.sleep(0))
        with pytest.raises(chat_runs.ChatCapacityReached):
            chat_runs.start_run(alice, "alice", alice_second, "two", "auto", None)
        second = chat_runs.start_run(bob, "bob", bob_first, "three", "auto", None)
        with pytest.raises(chat_runs.ChatCapacityReached):
            chat_runs.start_run(bob, "charlie", bob_first, "four", "auto", None)
        assert not alice.get(alice_second)["messages"]
    finally:
        release.set()
        await asyncio.gather(*(run.task for run in (first, second) if run is not None))
    assert not chat_runs.active_chat_ids("alice")


@pytest.mark.asyncio
async def test_cancelled_run_reports_transcript_write_failure(tmp_path, monkeypatch):
    store = ChatStore(tmp_path, "alice")
    chat_id = store.create()["id"]
    waiting = asyncio.Event()

    async def hold(*args, **kwargs):
        waiting.set()
        await asyncio.Future()

    monkeypatch.setattr(runtime, "run_agent_operation", hold)
    monkeypatch.setattr(store, "append", Mock(side_effect=OSError("Cannot write cancellation")))
    run = chat_runs.start_run(store, "alice", chat_id, "question", "auto", None)
    try:
        await asyncio.wait_for(waiting.wait(), 5)
    finally:
        run.cancel()
        await asyncio.wait_for(run.task, 5)

    assert run.events[-1]["type"] == "error"
    assert run.events[-1]["error"] == "failed"
    assert [message["role"] for message in store.get(chat_id)["messages"]] == ["user"]
    assert not chat_runs.active_chat_ids("alice")


@pytest.mark.asyncio
async def test_mutation_stays_reserved_when_request_is_cancelled(tmp_path):
    store = ChatStore(tmp_path, "alice")
    chat_id = store.create()["id"]
    entered, finish = asyncio.Event(), asyncio.Event()

    async def mutation():
        entered.set()
        await finish.wait()

    request = asyncio.create_task(chat_runs.run_chat_mutation("alice", chat_id, mutation))
    await entered.wait()
    task = chat_runs._mutations["alice", chat_id]
    try:
        request.cancel()
        with pytest.raises(asyncio.CancelledError):
            await request
        with pytest.raises(chat_runs.ChatBusy):
            chat_runs.start_run(store, "alice", chat_id, "question", "auto", None)
    finally:
        finish.set()
        await task
    assert ("alice", chat_id) not in chat_runs._mutations


@pytest.mark.asyncio
async def test_queued_requests_use_live_agent_after_restart(monkeypatch):
    old = SimpleNamespace(query=Mock(side_effect=AssertionError("retired agent used")), enable_web=True)
    live = SimpleNamespace(
        query=Mock(return_value="local answer"), enable_web=False, last_query_cached=False
    )
    monkeypatch.setattr(runtime, "agent", old)
    monkeypatch.setattr(runtime, "multihop_agent", Mock())

    async def queued(operation, *args, principal_id=None, **kwargs):
        assert principal_id == "alice"
        monkeypatch.setattr(runtime, "agent", live)
        return operation(*args, **kwargs)

    monkeypatch.setattr(runtime, "run_agent_operation", queued)
    request = QueryRequest(query="question", use_multihop=True)
    assert (await query.query_endpoint(request, principal_id="alice")).answer == "local answer"
    live.query.assert_called_once_with("question", use_tools=False)
    old.query.assert_not_called()
    runtime.multihop_agent.query.assert_not_called()


@pytest.mark.asyncio
async def test_osint_and_cache_operations_resolve_live_agent(monkeypatch):
    retired = Mock()
    live = SimpleNamespace(
        query=Mock(return_value="local answer"), enable_web=False,
        cache=SimpleNamespace(clear=Mock(return_value=4), get_stats=Mock(return_value={"entries": 5})),
    )

    async def queued(operation, *args, **kwargs):
        monkeypatch.setattr(runtime, "agent", live)
        return operation(*args)

    monkeypatch.setattr(runtime, "run_agent_operation", queued)
    monkeypatch.setattr(runtime, "run_agent_diagnostic", queued)
    monkeypatch.setattr(runtime, "agent", retired)
    assert await osint._ask_agent("question", "alice") == "local answer"
    live.query.assert_called_once_with("question", use_tools=False)
    monkeypatch.setattr(runtime, "agent", retired)
    assert (await session.clear_cache())["message"] == "Cache cleared (4 entries)"
    monkeypatch.setattr(runtime, "agent", retired)
    assert (await session.cache_stats())["data"] == {"entries": 5}
    retired.query.assert_not_called()
    retired.cache.clear.assert_not_called()
    retired.cache.get_stats.assert_not_called()
