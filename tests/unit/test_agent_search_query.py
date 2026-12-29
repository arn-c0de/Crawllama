"""Search-term preprocessing and its integration with the tool flow."""

from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from core.agent.search_query import extract_explicit_search_query, normalize_extracted_query
from core.agent.tools_flow import ToolsFlow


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
    assert flow.extract_search_query(question) == "Which district"  # Invalid model output falls back to normalized input.
