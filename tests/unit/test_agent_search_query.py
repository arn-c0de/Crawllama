"""Search-term preprocessing and its integration with the tool flow."""

from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from core.agent.privacy_guard import PRIVACY_REFUSAL_EN
from core.agent.search_query import extract_explicit_search_query, normalize_extracted_query
from core.agent.tools_flow import ToolsFlow
from tools.wiki_lookup import LOOKUP_FAILED, NO_ARTICLE


@pytest.mark.parametrize(("request_text", "expected"), [
    ('Suche im Internet nach "Berlin Mitte"!', "Berlin Mitte"),
    ("GOOGLE for 'C++  tutorial'...", "C++ tutorial"),
    ("look up Python 3.12?", "Python 3.12"),
])
def test_explicit_queries_skip_model(request_text, expected):
    assert extract_explicit_search_query(request_text) == expected
    assert ToolsFlow(None).extract_search_query(request_text) == expected


@pytest.mark.parametrize("reply", [None, " ...?!", "Return ONLY the search term", "How can I help?"])
def test_failed_extractions_have_no_term(reply):
    assert normalize_extracted_query(reply) == ""


def test_model_extraction_uses_same_normalization_and_falls_back_to_input():
    generate = Mock(side_effect=['"Berlin\n Mitte".', "Return only the search term", None])
    flow = ToolsFlow(SimpleNamespace(
        llm=SimpleNamespace(generate=generate),
        session=SimpleNamespace(conversation_history=[]),
    ))
    question = "Which district?"
    assert flow.extract_search_query(question) == "Berlin Mitte"
    assert flow.extract_search_query(question) == question
    assert flow.extract_search_query(question) == question


def _followup_flow(reply):
    agent = SimpleNamespace(
        llm=SimpleNamespace(generate=Mock(return_value=reply)), tools=[], config={},
        session=SimpleNamespace(
            conversation_history=[{"query": "Who is Jane Doe?", "response": "A neighbour."}], last_search_results=[]),
        _depends_on_conversation=lambda query: True,
        _is_prompt_injection_attempt=lambda query: False,
        _is_connection_analysis=lambda query: False,
    )
    flow = ToolsFlow(agent)
    flow.decide_which_tool = Mock(return_value="web_search")
    flow.execute_selected_tool = Mock(return_value="evidence")
    flow.generate_final_answer = Mock(return_value="answer")
    return flow


def test_followup_without_a_search_term_still_names_its_topic():
    flow = _followup_flow("")
    assert flow.query_with_tools("And what is her job?") == "answer"
    term = flow.execute_selected_tool.call_args.args[1]
    assert "And what is her job? (Who is Jane Doe? A neighbour.)" in term
    assert flow.generate_final_answer.call_args.args[0] == (
        "And what is her job?\n\nPrevious question: Who is Jane Doe?\nPrevious answer: A neighbour.")


def test_search_term_cannot_bypass_the_private_person_check():
    flow = _followup_flow("Jane Doe home address")
    assert flow.query_with_tools("Where does she live?") == PRIVACY_REFUSAL_EN
    flow.execute_selected_tool.assert_not_called()


@pytest.mark.parametrize("notice", [NO_ARTICLE, f"{LOOKUP_FAILED}: ConnectTimeout"])
def test_missing_article_is_no_evidence_and_searches_the_web(notice):
    flow = _followup_flow("Alan Turing")
    del flow.execute_selected_tool
    flow.decide_which_tool.return_value = "wiki_lookup"
    flow.agent.tools = [SimpleNamespace(name="wiki_lookup", func=lambda query: notice)]

    def search(query, original):
        flow.agent.session.last_search_results = [{"url": "https://example.org"}]
        return "web evidence"

    flow.execute_web_search = Mock(side_effect=search)
    assert flow.query_with_tools("Who was Alan Turing?") == "answer"
    assert flow.generate_final_answer.call_args.args[1] == "web evidence"
    assert flow.generate_final_answer.call_args.kwargs["append_sources"] is True
