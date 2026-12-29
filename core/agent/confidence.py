"""Estimate SearchAgent answer confidence for adaptive escalation."""

from core.agent.constants import is_failure_answer
from utils.patterns import contains_any_word

_ERROR_INDICATORS = ["error", "failed", "not found", "unavailable", "sorry"]
_UNCERTAINTY_INDICATORS = ["might", "maybe", "possibly", "unclear", "unsure"]
_ERROR_SCAN_CHARS = 120


def estimate_confidence(answer: object) -> float:
    """Score an answer by its wording and length, rejecting failed generations."""
    if not isinstance(answer, str) or is_failure_answer(answer):
        return 0.0

    length = len(answer)
    if length < 10:
        return 0.3

    # Later mentions of an error may simply explain the topic of the answer.
    if contains_any_word(answer[:_ERROR_SCAN_CHARS], _ERROR_INDICATORS):
        return 0.4
    if length < 50 or contains_any_word(answer, _UNCERTAINTY_INDICATORS):
        return 0.6
    return 0.75 if length < 200 else 0.85
