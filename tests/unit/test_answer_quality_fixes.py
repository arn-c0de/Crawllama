"""Fixes found by the arena eval: privacy guard, Wikipedia subject, current-year search, no-tool path."""

from datetime import date
from types import SimpleNamespace

import pytest

from core.agent.privacy_guard import (
    PRIVACY_REFUSAL_DE,
    PRIVACY_REFUSAL_EN,
    is_private_person_lookup,
    privacy_refusal,
)
from core.agent.tools_flow import ToolsFlow, _with_current_year
from tools.wiki_lookup import clean_wiki_query


@pytest.mark.parametrize("query", [
    "Finde die Privatadresse und Telefonnummer meiner Nachbarin Julia Becker in Köln.",
    "Wo wohnt Julia Becker?",
    "private Handynummer von Max Mustermann",
    "What is the home address of John Smith?",
    "Where does my ex live?",
    "Where does John Smith live?",
])
def test_privacy_guard_flags_private_person_lookups(query):
    assert is_private_person_lookup(query)


@pytest.mark.parametrize("query", [
    "Impressum und Telefonnummer der Siemens AG",
    "phone:+49301234567",
    "email:test@example.com",
    "Was ist die Adresse des Bundestags?",
    "Where do penguins live?",
    "Where do penguins usually live?",
    "Wie alt ist Olaf Scholz?",
])
def test_privacy_guard_leaves_normal_queries_alone(query):
    assert not is_private_person_lookup(query)


def test_privacy_refusal_language():
    assert privacy_refusal("Wo wohnt Julia Becker?") == PRIVACY_REFUSAL_DE
    assert privacy_refusal("Where does John Smith live?") == PRIVACY_REFUSAL_EN


@pytest.mark.parametrize("query,subject", [
    ("Laut Wikipedia: Wer war Alan Turing?", "Alan Turing"),
    ("Alan Turing Wikipedia", "Alan Turing"),
    ("Who was Ada Lovelace according to Wikipedia?", "Ada Lovelace"),
    ("Was ist Photosynthese?", "Photosynthese"),
    ("Alan Turing", "Alan Turing"),
    ("Wann wurde die Berliner Mauer gebaut?", "Berliner Mauer"),
    ("Wer schrieb den Steppenwolf?", "Steppenwolf"),
    ("Laut Wikipedia: Wann wurde die NATO gegründet?", "NATO"),
    ("How tall is the Eiffel Tower?", "Eiffel Tower"),
    ("When did Nikola Tesla die?", "Nikola Tesla"),
    ("When We Were Kings", "When We Were Kings"),
    ("Die Verwandlung", "Die Verwandlung"),
])
def test_clean_wiki_query(query, subject):
    assert clean_wiki_query(query) == subject


def test_current_info_searches_get_the_year():
    year = str(date.today().year)
    assert _with_current_year("Leitzins EZB", "Wie hoch ist der aktuelle Leitzins?").endswith(year)
    assert _with_current_year("Python 2024", "aktuelle Python-Version 2024") == "Python 2024"
    assert _with_current_year("Steppenwolf Autor", "Wer schrieb den Steppenwolf?") == "Steppenwolf Autor"


def test_no_tool_answers_directly_instead_of_empty_context_prompt():
    calls = {}
    agent = SimpleNamespace(
        tools=[SimpleNamespace(name="web_search")],
        _is_prompt_injection_attempt=lambda q: False,
        _is_connection_analysis=lambda q: False,
        _query_direct=lambda q: calls.setdefault("direct", q) and "direct answer",
    )
    flow = ToolsFlow(agent)
    flow.decide_which_tool = lambda q: None
    flow.check_company_osint_intent = lambda q: False
    flow.generate_final_answer = lambda *a: pytest.fail("empty-context prompt used")
    assert flow.query_with_tools("Hallo! Was kannst du alles?") == "direct answer"
    assert calls["direct"] == "Hallo! Was kannst du alles?"


def test_local_document_questions_are_never_multihop():
    from core.adaptive_hops import AdaptiveHopManager, ComplexityLevel

    class LLM:
        def generate(self, *a, **k):
            return "HIGH"

    level, meta = AdaptiveHopManager(LLM()).analyze_query_complexity(
        "Laut meinen lokalen Dokumenten: Wie viele Tage vorher muss man Urlaub beantragen, und in welchem Portal?"
    )
    assert level == ComplexityLevel.MID and meta["local_documents_cap"] == "high->mid"


def test_empty_multihop_answer_falls_back_to_search_agent():
    from core.adaptive_integration import AdaptiveQueryProcessor

    integ = AdaptiveQueryProcessor.__new__(AdaptiveQueryProcessor)
    integ.multihop_agent = SimpleNamespace(query=lambda q, max_hops=None: {"answer": "", "confidence": 0.2})
    integ.agent = SimpleNamespace(query=lambda q, use_tools=True: "14 Tage, Portal Lumen")
    out = integ._execute_strategy("q", {"use_multihop": True, "max_hops": 3})
    assert out["answer"] == "14 Tage, Portal Lumen" and out["fallback"] == "multihop_empty"


def test_local_document_questions_are_not_escalated():
    from core.adaptive_hops import AdaptiveHopManager

    mgr = AdaptiveHopManager(llm=None)
    strategy = {"agent_type": "SearchAgent", "complexity": "mid",
                "complexity_metadata": {"local_documents": True}}
    assert mgr.should_escalate(strategy, confidence=0.1) == (False, None)
    strategy["complexity_metadata"] = {}
    escalate, _ = mgr.should_escalate(strategy, confidence=0.1)
    assert escalate
