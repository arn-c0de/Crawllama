"""Watching an answer while it is written must not change what is returned."""
import asyncio
import json
import threading
from unittest.mock import Mock

import pytest

from api.chat_runs import ChatRun, RunCancelled
from api.chats import new_message
from core import live_draft, llm_client
from core.llm_client import OllamaClient


def frames(*items):
    response = Mock(status_code=200)
    response.iter_content.return_value = [json.dumps(item).encode() + b"\n" for item in items]
    return response


ANSWER = ({"thinking": "hm"}, {"response": "Hel"}, {"response": "lo"}, {"response": "", "done": True, "eval_count": 3})


@pytest.fixture
def client():
    client = OllamaClient(max_requests_per_minute=0)
    client.session = Mock()
    client._ensure_connection = Mock(return_value=True)
    client._emit_usage = Mock()
    return client


@pytest.mark.parametrize("stream", [True, False])
def test_listener_sees_the_answer_but_not_the_reasoning(client, stream):
    client.session.post.return_value = frames(*ANSWER)
    seen = []
    with live_draft.listen(lambda *event: seen.append(event)):
        assert client.generate("q", stream=stream) == "Hello"
    assert seen == [("start", ""), ("thinking", ""), ("text", "Hel"), ("text", "lo"), ("tick", "")]
    assert client.session.post.call_args.kwargs["json"]["stream"] is True
    client._emit_usage.assert_called_once()


@pytest.mark.parametrize("options", [{"system_prompt": "You classify."}, {"purpose": "decision"}])
def test_internal_calls_only_report_progress(client, options):
    client._thinking_capable = "no"
    client.session.post.return_value = frames(*ANSWER)
    seen = []
    with live_draft.listen(lambda *event: seen.append(event)):
        assert client.generate("q", **options) == "Hello"
    assert set(seen) == {("tick", "")}


def test_answers_that_may_be_withheld_are_not_shown_early(client):
    client.hallu_enabled = True
    client.hallu_detector = Mock(config={"warning_mode": "block"})
    client._review_answer = Mock(return_value="withheld")
    client.session.post.return_value = frames(*ANSWER)
    seen = []
    with live_draft.listen(lambda *event: seen.append(event)):
        assert client.generate("q") == "withheld"
    assert set(seen) == {("tick", "")}


def test_reasoning_that_used_the_budget_is_still_retried(client):
    client.session.post.side_effect = [
        frames({"thinking": "hm"}, {"response": "", "done": True, "done_reason": "length"}), frames(*ANSWER),
    ]
    client._retry_payload = Mock(side_effect=lambda payload, _prompt: payload)
    with live_draft.listen(lambda *_event: None):
        assert client.generate("q") == "Hello"
    client._retry_payload.assert_called_once()


def test_stopping_closes_the_connection_without_a_retry(client):
    response = client.session.post.return_value = frames(*ANSWER)

    def stop(event, _text):
        if event == "text":
            raise RunCancelled

    with live_draft.listen(stop), pytest.raises(RunCancelled):
        client.generate("q")
    response.close.assert_called_once()
    client.session.post.assert_called_once()


@pytest.mark.asyncio
async def test_late_followers_get_the_whole_draft_and_a_new_answer_replaces_it():
    run = ChatRun(new_message("user", "q"), "auto")
    run.on_draft("start", "")
    run.on_draft("text", "first ")
    run.on_telemetry("llm.completed", {}, 0, 0, "ok", None)
    await asyncio.sleep(0)
    stream = run.stream()

    async def draft():
        while True:
            event = json.loads(await asyncio.wait_for(anext(stream), 2))
            if event["type"] == "draft":
                return event["text"], event["reset"]

    assert await draft() == ("first ", True)
    run.on_draft("text", "attempt")
    run.on_telemetry("llm.completed", {}, 0, 0, "ok", None)
    assert await draft() == ("attempt", False)
    run.on_draft("start", "")
    assert await draft() == ("", True)
    await stream.aclose()


def test_waiting_for_the_model_can_be_aborted(client):
    """A model that is still loading sends nothing, not even headers."""
    release = threading.Event()
    response = frames(*ANSWER)
    closed = threading.Event()
    response.close.side_effect = closed.set

    def slow(*_args, **_kwargs):
        release.wait(10)
        return response

    client.session.post.side_effect = slow

    def stop(event, _text):
        if event == "waiting":
            raise RunCancelled

    with live_draft.listen(stop), pytest.raises(RunCancelled):
        client.generate("q")
    assert not closed.is_set()
    release.set()
    assert closed.wait(5)


def test_cancelled_header_wait_keeps_its_slot_until_the_provider_returns(client, monkeypatch):
    slots = threading.BoundedSemaphore(1)
    monkeypatch.setattr(llm_client, "_header_wait_slots", slots)
    release = threading.Event()
    closed = threading.Event()
    response = frames(*ANSWER)
    response.close.side_effect = closed.set

    def wait_for_provider(*args, **kwargs):
        release.wait(5)
        return response

    client.session.post.side_effect = wait_for_provider

    def stop(event, _text):
        if event == "waiting":
            raise RunCancelled

    try:
        with live_draft.listen(stop):
            with pytest.raises(RunCancelled):
                client.generate("first")
            with pytest.raises(RunCancelled):
                client.generate("second")
        client.session.post.assert_called_once()
    finally:
        release.set()
    assert closed.wait(5)
    assert slots.acquire(timeout=5)
    slots.release()


def test_request_errors_reach_the_caller_unchanged(client):
    client.session.post.side_effect = ValueError("bad")
    with live_draft.listen(lambda *_event: None), pytest.raises(ValueError, match="bad"):
        client.generate("q")


@pytest.mark.asyncio
async def test_silence_is_reported_once_per_call(monkeypatch):
    monkeypatch.setattr("api.chat_runs._WAITING_NOTICE_SECONDS", 0)
    run = ChatRun(new_message("user", "q"), "auto")
    for event in ("start", "waiting", "waiting", "waiting", "thinking", "thinking", "start", "waiting", "waiting"):
        run.on_draft(event, "")
    await asyncio.sleep(0)
    assert [event["step"] for event in run.events] == ["waiting", "thinking", "waiting"]


@pytest.mark.asyncio
async def test_live_draft_is_bounded_before_queueing_updates(monkeypatch):
    monkeypatch.setattr("api.chat_runs._MAX_DRAFT_CHARS", 8)
    run = ChatRun(new_message("user", "q"), "auto")
    run.on_draft("start", "")
    run.on_draft("text", "0123456789")
    run.on_draft("text", "discarded")
    assert not run._pending_draft
    await asyncio.sleep(0)
    assert run.draft == "01234567"
