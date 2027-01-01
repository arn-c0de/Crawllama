"""Ollama transport-independent decoding and streamed client behavior."""

from unittest.mock import Mock

import pytest
import requests

from core.llm_client import OllamaClient
from core.ollama_http import OllamaSession, check_status, iter_reply_lines
from core.ollama_response import decision_text, generate_text, retry_budget


def _ndjson_chunks(lines):
    return [(line.encode() if isinstance(line, str) else line) + b"\n" for line in lines]


def test_ollama_session_does_not_follow_or_read_redirect(monkeypatch):
    response = requests.Response()
    response.status_code = 307
    response.headers["Location"] = "https://other.example/"
    response.raw = Mock(_original_response=None)
    send = Mock(return_value=response)
    monkeypatch.setattr(requests.adapters.HTTPAdapter, "send", send)
    with OllamaSession() as session, session.post("https://ollama.example/api/generate", json={}) as reply:
        with pytest.raises(requests.HTTPError, match="redirect"):
            check_status(reply)
    send.assert_called_once()
    response.raw.stream.assert_not_called()


def test_stream_frames_are_bounded_and_can_span_chunks(monkeypatch):
    monkeypatch.setattr("core.ollama_http._REPLY_LIMIT", 7)
    response = Mock()
    response.iter_content.return_value = [b"a", b"b\nc", b"d", b"efgh"]
    lines = iter_reply_lines(response)
    assert next(lines) == b"ab"
    with pytest.raises(ValueError, match="size limit"):
        next(lines)


def test_ollama_closes_oversized_buffered_response(monkeypatch):
    monkeypatch.setattr("core.ollama_http._REPLY_LIMIT", 4)
    response = requests.Response()
    response.status_code = 200
    response.raw = Mock(_original_response=None)
    response.raw.stream.return_value = iter([b"abc", b"de"])
    monkeypatch.setattr(requests.adapters.HTTPAdapter, "send", Mock(return_value=response))
    with OllamaSession() as session, pytest.raises(ValueError, match="size limit"):
        session.get("https://ollama.example/api/tags")
    response.raw.close.assert_called_once()


@pytest.fixture
def client():
    client = OllamaClient(max_requests_per_minute=0)
    client.session = Mock()
    client._emit_usage = Mock()
    return client


def test_stream_callback_and_final_usage(client):
    response = client.session.post.return_value
    response.iter_content.return_value = _ndjson_chunks([
        b"   ", b'{"thinking":"hidden"}', b'{"response":"Hello"}',
        b'{"response":"!","done":true,"eval_count":2}', b"ignored",
    ])
    seen = []
    assert list(client.stream_generate("q", callback=seen.append)) == ["Hello", "!"]
    assert seen == ["Hello", "!"]
    client._emit_usage.assert_called_once()
    assert client._emit_usage.call_args.args[0]["eval_count"] == 2
    response.close.assert_called_once()


def test_collected_generation_handles_metadata_only_final_frame(client):
    response = client.session.post.return_value
    response.iter_content.return_value = _ndjson_chunks(['{"response":"A"}', '{"response":"B"}', '{"done":true}'])
    assert client.generate("q", stream=True) == "AB"
    client._emit_usage.assert_called_once()
    response.close.assert_called_once()


def test_early_cancellation_closes_response(client):
    response = client.session.post.return_value
    response.iter_content.return_value = _ndjson_chunks([b'{"response":"A"}', b'{"response":"B"}'])
    stream = client.stream_generate("q")
    assert next(stream) == "A"
    stream.close()
    response.close.assert_called_once()
    client._emit_usage.assert_not_called()


def test_stream_failure_does_not_return_partial_answer_or_echo_error(client):
    response = client.session.post.return_value
    response.iter_content.return_value = _ndjson_chunks([b'{"response":"A"}', b'{"error":"private text"}'])
    with pytest.raises(ValueError, match="generation error") as exc:
        client.generate("q", stream=True)
    assert "private text" not in str(exc.value)
    response.close.assert_called_once()


@pytest.mark.parametrize("reply", [[], {"response": None}, {"error": "failed"}])
def test_invalid_replies_are_rejected(reply):
    with pytest.raises(ValueError):
        generate_text(reply)


def test_decision_strips_incomplete_reasoning_and_preserves_ordinary_text():
    assert decision_text("<think>one\ntwo</think> web_search <think>more") == "web_search"
    assert decision_text("  unchanged ") == "  unchanged "


@pytest.mark.parametrize(("budget", "expected"), [(2048, 4096), (12000, 16384), (18000, 18000)])
def test_retry_budget(budget, expected):
    assert retry_budget(budget) == expected


def test_failed_http_stream_is_closed_before_iteration(client):
    response = client.session.post.return_value
    response.raise_for_status.side_effect = requests.HTTPError("bad status")
    with pytest.raises(requests.HTTPError):
        list(client.stream_generate("q"))
    response.close.assert_called_once()
    response.iter_content.assert_not_called()


def test_truncated_stream_does_not_return_partial_answer(client):
    response = client.session.post.return_value
    response.iter_content.return_value = _ndjson_chunks([b'{"response":"partial","done":false}'])
    with pytest.raises(ValueError, match="final frame"):
        client.generate("q", stream=True)
    response.close.assert_called_once()


@pytest.mark.parametrize("status", [400, 401, 403, 404, 422, 429, 503])
def test_generate_retries_only_transient_http_errors(client, status, caplog):
    client.retry_min_wait = client.retry_max_wait = 0
    response = client.session.post.return_value
    response.status_code = status
    response.raise_for_status.side_effect = requests.HTTPError("private data", response=response)
    with pytest.raises(requests.HTTPError):
        client.generate("question")
    attempts = 3 if status in {429, 503} else 1
    assert response.close.call_count == attempts
    assert client.session.get.return_value.close.call_count == attempts
    assert "private data" not in caplog.text


def test_invalid_json_does_not_repeat_generation(client):
    response = client.session.post.return_value
    response.json.side_effect = requests.exceptions.JSONDecodeError("private", "secret", 0)
    with pytest.raises(ValueError, match="Invalid Ollama JSON"):
        client.generate("q")
    response.close.assert_called_once()
    client._emit_usage.assert_not_called()


@pytest.mark.parametrize("reply", [{}, {"response": "partial", "done": False}, {"done": "false"}])
def test_non_streaming_incomplete_replies(client, reply):
    client.session.post.return_value.json.return_value = reply
    with pytest.raises(ValueError):
        client.generate("q")
    client._emit_usage.assert_not_called()


def test_decision_callback_never_receives_reasoning_split_across_frames(client):
    client._thinking_capable = "no"
    client.session.post.return_value.iter_content.return_value = _ndjson_chunks([
        '{"response":"<THI"}', '{"response":"NK>outer<think>inner</think>hidden"}',
        '{"response":"</think>route","done":true}',
    ])
    seen = []
    assert list(client.stream_generate("q", callback=seen.append, purpose="decision")) == ["route"]
    assert seen == ["route"]


def test_callback_error_closes_stream_immediately(client):
    response = client.session.post.return_value
    response.iter_content.return_value = _ndjson_chunks(['{"response":"a"}', '{"done":true}'])
    with pytest.raises(RuntimeError):
        next(client.stream_generate("q", callback=Mock(side_effect=RuntimeError)))
    response.close.assert_called_once()


def test_chat_uses_per_request_window_and_reports_usage(client):
    response = client.session.post.return_value
    response.json.return_value = {"message": {"content": "answer"}, "eval_count": 3}
    messages = [{"role": "user", "content": "x" * 100 + "end?"}]
    assert client.chat(messages, num_ctx=20, max_tokens=10) == "answer"
    body = client.session.post.call_args.kwargs["json"]
    assert body["options"]["num_ctx"] == 20
    content = body["messages"][0]["content"]
    assert len(content) == 40 and content.endswith("end?")
    assert len(messages[0]["content"]) == 104
    client._emit_usage.assert_called_once()
    response.close.assert_called_once()


@pytest.mark.parametrize("reply", [{"message": []}, {"message": {"content": 1}}, {"error": "private"}])
def test_chat_rejects_malformed_results(client, reply):
    response = client.session.post.return_value
    response.json.return_value = reply
    with pytest.raises(ValueError):
        client.chat([])
    response.close.assert_called_once()
    client._emit_usage.assert_not_called()


@pytest.mark.parametrize("vector", [[], None, [True], ["1"], [float("nan")], [float("inf")], [10**400]])
def test_invalid_embedding_is_rejected(client, vector):
    response = client.session.post.return_value
    response.json.return_value = {"embedding": vector}
    with pytest.raises(ValueError):
        client.get_embeddings("text")
    response.close.assert_called_once()


def test_retry_skipped_when_no_more_space_for_reasoning(client):
    client.session.post.return_value.json.return_value = {
        "response": "", "thinking": "abc", "done_reason": "length",
    }
    assert client.generate("q" * 120, num_ctx=60, max_tokens=30) == ""
    client.session.post.assert_called_once()
