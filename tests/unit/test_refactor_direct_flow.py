"""The direct-answer collaborator that now owns follow-ups and answers."""
from types import SimpleNamespace

from core.agent.constants import EMPTY_ANSWER_NOTICE
from core.agent.direct_flow import DIRECT_ANSWER_SYSTEM_PROMPT, DirectFlow

FOLLOWUP = "und wo wohnt sie?"
FRESH_QUESTION = "Wie wird das Wetter morgen in Berlin?"
HISTORY = [{"query": "Wer ist Ada Lovelace?", "response": "Ada Lovelace war Mathematikerin."}]


class _ContextManager:
    """Collects the prompts built for a direct answer."""

    def __init__(self):
        self.prompts = []

    def build_prompt(self, *, system_prompt, user_query, context):
        self.prompts.append((system_prompt, user_query, context))
        return f"{system_prompt}\n{user_query}\n{context}"


class _LLM:
    def __init__(self, reply="Antwort"):
        self.reply = reply
        self.prompts = []

    def generate(self, *, prompt, stream=False):
        self.prompts.append((prompt, stream))
        return self.reply


def _flow(history=(), reply="Antwort", config=None, context="letzte Frage/Antwort"):
    agent = SimpleNamespace(
        llm=_LLM(reply),
        config={} if config is None else config,
        context_manager=_ContextManager(),
        session=SimpleNamespace(conversation_history=list(history)),
        context_builder=SimpleNamespace(build_conversation_context=lambda: context),
    )
    return DirectFlow(agent), agent


def test_followup_answer_carries_the_conversation_context():
    flow, agent = _flow(history=HISTORY)

    assert flow.answer(FOLLOWUP) == "Antwort"

    system_prompt, user_query, context = agent.context_manager.prompts[0]
    assert system_prompt == DIRECT_ANSWER_SYSTEM_PROMPT
    assert user_query == FOLLOWUP
    assert context == "letzte Frage/Antwort"
    assert agent.llm.prompts[0][0].endswith("letzte Frage/Antwort")


def test_fresh_question_is_answered_without_context():
    flow, agent = _flow(history=HISTORY)

    flow.answer(FRESH_QUESTION)

    assert agent.context_manager.prompts[0][2] == ""


def test_empty_reply_becomes_the_notice():
    flow, _ = _flow(reply="   ")

    assert flow.answer_with_context(FRESH_QUESTION, "") == EMPTY_ANSWER_NOTICE


def test_nothing_depends_on_the_conversation_without_history():
    flow, _ = _flow()

    assert flow.depends_on_conversation(FOLLOWUP) is False
    assert flow.followup_context(FOLLOWUP) == ""


def test_names_from_the_history_make_a_question_a_followup():
    flow, _ = _flow(history=HISTORY)

    # No pronoun, but it names a person from the previous turn.
    assert flow.depends_on_conversation("Wann wurde Ada Lovelace geboren?") is True
    assert flow.depends_on_conversation(FRESH_QUESTION) is False


def test_recent_names_respect_the_configured_blacklist():
    history = [{"query": "Wer ist Ada Lovelace?", "response": "Ada Lovelace, Grace Hopper"}]

    flow, _ = _flow(history=history, config={"context": {"name_blacklist": ["Grace Hopper"]}})

    assert flow.recent_names() == ["Ada Lovelace"]


def test_search_agent_keeps_its_public_entry_points(tmp_path):
    from core.agent.agent import SearchAgent
    from core.agent.session import SessionManager

    agent = SearchAgent.__new__(SearchAgent)
    agent.session = SessionManager(session_file=tmp_path / "session.json")

    assert isinstance(agent.direct_flow, DirectFlow)
    assert agent.depends_on_conversation(FOLLOWUP) is False
