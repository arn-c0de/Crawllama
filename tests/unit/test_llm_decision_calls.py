"""Fast internal decisions: no reasoning, short caps, one tool-routing call."""

from types import SimpleNamespace

import pytest

from core.agent.tools_flow import _ARITHMETIC_ONLY, _CURRENT_INFO, ToolsFlow, _parse_tool_choice
from core.llm_client import OllamaClient


class _Resp:
    status_code = 200

    def __init__(self, payload):
        self._payload = payload

    def raise_for_status(self):
        pass

    def close(self):
        pass

    def json(self):
        return self._payload


def _client(capabilities, response="web_search", think=None, probe_reply="OK"):
    client = OllamaClient.__new__(OllamaClient)
    client.model = "qwen3:4b"
    client.base_url = "http://127.0.0.1:11434"
    client.timeout = 5
    client.temperature = 0.0
    client.max_tokens = 4096
    client.num_ctx = 0
    client.hallu_enabled = False
    client.think = think
    client._thinking_capable = None
    client._wait_for_rate_limit = lambda: None
    client._ensure_connection = lambda: None
    sent = []

    class Session:
        def post(self, url, json=None, **kw):
            sent.append((url.rsplit("/", 1)[-1], json))
            if url.endswith("/show"):
                if capabilities is Exception:
                    raise RuntimeError("no /api/show")
                return _Resp({"capabilities": capabilities})
            if json.get("prompt") == "Reply with exactly one word: OK":
                return _Resp({"response": probe_reply})
            return _Resp({"response": response})

    client.session = Session()
    return client, sent


def _generate_body(sent):
    return [body for ep, body in sent if ep == "generate"][-1]


def test_decision_on_thinking_model_disables_reasoning_and_keeps_cap():
    client, sent = _client(["completion", "thinking"])
    client.generate("q", purpose="decision", max_tokens=12)
    body = _generate_body(sent)
    assert body["think"] is False and body["options"]["num_predict"] == 12


def test_decision_on_plain_model_sends_no_think_flag():
    client, sent = _client(["completion"])
    client.generate("q", purpose="decision", max_tokens=12)
    body = _generate_body(sent)
    assert "think" not in body and body["options"]["num_predict"] == 12


def test_unknown_capability_drops_cap_so_decision_is_never_truncated():
    client, sent = _client(Exception)
    client.generate("q", purpose="decision", max_tokens=12)
    body = _generate_body(sent)
    assert "think" not in body and body["options"]["num_predict"] == 4096


def test_always_reasoning_model_gets_no_flag_and_no_cap():
    # thinking-only variants ignore think=False and leak untagged reasoning
    client, sent = _client(["completion", "thinking"], probe_reply="Okay, let's see. The user")
    client.generate("q", purpose="decision", max_tokens=12)
    body = _generate_body(sent)
    assert "think" not in body and body["options"]["num_predict"] == 4096

    client, sent = _client(["thinking"], think=False, probe_reply="Okay, let's see")
    client.generate("q")
    assert "think" not in _generate_body(sent)


def test_capability_probe_runs_once():
    client, sent = _client(["thinking"])
    client.generate("a", purpose="decision", max_tokens=5)
    client.generate("b", purpose="decision", max_tokens=5)
    assert [ep for ep, _ in sent].count("show") == 1


def test_answers_keep_model_default_unless_configured():
    client, sent = _client(["thinking"])
    client.generate("q")
    assert "think" not in _generate_body(sent)
    assert not any(ep == "show" for ep, _ in sent)  # no probe needed

    client, sent = _client(["thinking"], think=False)
    client.generate("q")
    assert _generate_body(sent)["think"] is False


def test_leaked_think_block_is_stripped_from_decisions_only():
    client, _ = _client(["completion"], response="<think>hmm</think>wiki_lookup")
    assert client.generate("q", purpose="decision", max_tokens=12) == "wiki_lookup"
    client, _ = _client(["completion"], response="<think>hmm</think>answer")
    assert client.generate("q").startswith("<think>")


# --------------------------------------------------------------------------- #
# tool routing                                                                 #
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize("q,expected", [
    ("Was ist 17 * 23? Antworte nur mit der Zahl.", True),
    ("(3+4)*2", True),
    ("Wie viel ist 80 - 25%?", True),
    ("Was ist die Hauptstadt von Australien?", False),
    ("Ist 4 eine gerade Zahl?", False),
])
def test_arithmetic_heuristic(q, expected):
    assert bool(_ARITHMETIC_ONLY.match(q)) is expected


@pytest.mark.parametrize("q,expected", [
    ("Was ist die aktuell neueste Python-Version?", True),
    ("What are the latest news about AI?", True),
    ("Inflation in Deutschland 2025", True),
    ("Wie alt ist er?", True),
    ("How old is Friedrich Merz?", True),
    ("Ist 4 eine gerade Zahl?", False),
    ("Was ist ein Altbau?", False),
    ("Wer schrieb Faust?", False),
])
def test_current_information_heuristic(q, expected):
    assert bool(_CURRENT_INFO.search(q.lower())) is expected


@pytest.mark.parametrize("raw,expected", [
    ("none", None), ("no", None), ("web_search", "web_search"), ("Web Search.", "web_search"),
    ("wiki", "wiki_lookup"), ("rag_search", "rag_search"), ("???", "web_search"),
])
def test_parse_tool_choice(raw, expected):
    assert _parse_tool_choice(raw.lower(), ["none", "web_search", "wiki_lookup", "rag_search"]) == expected


def _flow(llm_reply, tools=("web_search", "wiki_lookup")):
    calls = []

    class LLM:
        def generate(self, prompt, system_prompt=None, **kw):
            calls.append(kw)
            return llm_reply

    agent = SimpleNamespace(
        llm=LLM(),
        tools=[SimpleNamespace(name=t) for t in tools],
        context_manager=SimpleNamespace(truncate=lambda text, max_tokens: text),
    )
    return ToolsFlow(agent), calls


def test_routing_uses_one_short_llm_call():
    flow, calls = _flow("none")
    assert flow.decide_which_tool("Wer schrieb den Steppenwolf?") is None
    assert len(calls) == 1 and calls[0]["purpose"] == "decision" and calls[0]["max_tokens"] <= 16


def test_routing_logs_completion_without_the_model_reply(caplog):
    flow, _ = _flow("wiki_lookup private-text")
    with caplog.at_level("INFO", logger="crawllama"):
        assert flow.decide_which_tool("Wer schrieb den Steppenwolf?") == "wiki_lookup"

    assert "Completed LLM tool selection" in caplog.messages
    assert "wiki_lookup" not in caplog.text
    assert "private-text" not in caplog.text


def test_routing_logs_failure_without_provider_error_details(caplog, monkeypatch):
    flow, _ = _flow("none")

    def fail(**kwargs):
        raise RuntimeError("provider echoed private-text")

    monkeypatch.setattr(flow.agent.llm, "generate", fail)
    assert flow.decide_which_tool("Wer schrieb den Steppenwolf?") == "web_search"

    assert "LLM tool selection failed, falling back to web search" in caplog.messages
    assert "private-text" not in caplog.text


def test_routing_heuristics_skip_the_llm():
    flow, calls = _flow("web_search", tools=("web_search", "wiki_lookup", "rag_search"))
    assert flow.decide_which_tool("Was ist 17 * 23?") is None
    assert flow.decide_which_tool("Laut meinen lokalen Dokumenten: Budget?") == "rag_search"
    assert flow.decide_which_tool("Laut Wikipedia: Wer war Turing?") == "wiki_lookup"
    assert flow.decide_which_tool("Was gibt es heute Neues?") == "web_search"
    assert calls == []


def test_local_documents_skip_llm_routing_without_rag_tool():
    flow, calls = _flow("web_search")
    assert flow.decide_which_tool("Was steht in meinen lokalen Dokumenten?") is None
    assert calls == []


def test_answer_retried_when_reasoning_used_up_the_budget():
    client, sent = _client(["completion"])
    replies = iter([
        {"response": "", "thinking": "hmm " * 50, "done_reason": "length"},
        {"response": "Python 3.15", "thinking": "ok", "done_reason": "stop"},
    ])
    orig_post = client.session.post

    def post(url, json=None, **kw):
        if url.endswith("/generate") and json.get("prompt") == "q":
            sent.append(("generate", dict(json, options=dict(json["options"]))))
            return _Resp(next(replies))
        return orig_post(url, json=json, **kw)

    client.session.post = post
    assert client.generate("q") == "Python 3.15"
    budgets = [b["options"]["num_predict"] for ep, b in sent if ep == "generate" and b.get("prompt") == "q"]
    assert budgets == [4096, 8192]


def test_empty_decision_is_not_retried():
    client, sent = _client(["completion"], response="")
    client.generate("q", purpose="decision", max_tokens=12)
    assert [ep for ep, _ in sent].count("generate") == 1


def test_every_request_uses_the_same_context_window():
    """Ollama reloads the model whenever num_ctx changes, also for the capability probe."""
    client, sent = _client(["completion", "thinking"])
    client.num_ctx = 16384
    client.generate("q", purpose="decision", max_tokens=12)
    bodies = [body for endpoint, body in sent if endpoint == "generate"]
    assert len(bodies) == 2
    assert {body["options"]["num_ctx"] for body in bodies} == {16384}
