"""Ollama transport-independent decoding and streamed client behavior."""

from unittest.mock import Mock

import pytest
import requests

from core.llm_client import OllamaClient
from core.ollama_response import decision_text, generate_text, retry_budget


@pytest.fixture
def client():
    client = OllamaClient(max_requests_per_minute=0)
    client.session = Mock()
    client._emit_usage = Mock()
    return client


def test_stream_callback_and_final_usage(client):
    response = client.session.post.return_value
    response.iter_lines.return_value = [
        b"   ", b'{"thinking":"hidden"}', b'{"response":"Hello"}',
        b'{"response":"!","done":true,"eval_count":2}', b"ignored",
    ]
    seen = []
    assert list(client.stream_generate("q", callback=seen.append)) == ["Hello", "!"]
    assert seen == ["Hello", "!"]
    client._emit_usage.assert_called_once()
    assert client._emit_usage.call_args.args[0]["eval_count"] == 2
    response.close.assert_called_once()


def test_collected_generation_handles_metadata_only_final_frame(client):
    response = client.session.post.return_value
    response.iter_lines.return_value = ['{"response":"A"}', '{"response":"B"}', '{"done":true}']
    assert client.generate("q", stream=True) == "AB"
    client._emit_usage.assert_called_once()
    response.close.assert_called_once()


def test_early_cancellation_closes_response(client):
    response = client.session.post.return_value
    response.iter_lines.return_value = [b'{"response":"A"}', b'{"response":"B"}']
    stream = client.stream_generate("q")
    assert next(stream) == "A"
    stream.close()
    response.close.assert_called_once()
    client._emit_usage.assert_not_called()


def test_stream_failure_does_not_return_partial_answer_or_echo_error(client):
    response = client.session.post.return_value
    response.iter_lines.return_value = [b'{"response":"A"}', b'{"error":"private text"}']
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
    response.iter_lines.assert_not_called()


def test_truncated_stream_does_not_return_partial_answer(client):
    response = client.session.post.return_value
    response.iter_lines.return_value = [b'{"response":"partial","done":false}']
    with pytest.raises(ValueError, match="final frame"):
        client.generate("q", stream=True)
    response.close.assert_called_once()
