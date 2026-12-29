"""Check the score boundaries used by adaptive answer escalation."""

import pytest

from core.agent.confidence import estimate_confidence
from core.agent.constants import FAILURE_ANSWERS


@pytest.mark.parametrize("answer", [None, False, 42, [], {"answer": "text"}, b"text"])
def test_non_text_has_no_confidence(answer):
    assert estimate_confidence(answer) == 0.0


@pytest.mark.parametrize("notice", FAILURE_ANSWERS)
def test_generation_failure_overrides_length_and_wording(notice):
    assert estimate_confidence(notice) == 0.0
    assert estimate_confidence(f"  {notice}\n[1] https://example.org") == 0.0


@pytest.mark.parametrize(("length", "score"), [
    (0, 0.3), (9, 0.3), (10, 0.6), (49, 0.6), (50, 0.75), (199, 0.75), (200, 0.85),
])
def test_length_boundaries(length, score):
    assert estimate_confidence("a" * length) == score


def test_error_prefix_and_uncertainty_use_whole_words():
    assert estimate_confidence("Sorry") == 0.3
    assert estimate_confidence("MAYBE the page was NOT FOUND.") == 0.4
    assert estimate_confidence("a" * 119 + " error code") == 0.75
    assert estimate_confidence("a" * 200 + " MIGHT be true") == 0.6
    assert estimate_confidence("Mighty terror " * 20) == 0.85
