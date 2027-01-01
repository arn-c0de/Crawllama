"""Estimate SearchAgent answer confidence for adaptive escalation."""

from core.agent.constants import is_failure_answer
from utils.patterns import contains_any_word

# Answers come in the user's language. The German entries are phrases, because
# "leider" or "konnte nicht" alone also occur in ordinary statements.
_ERROR_INDICATORS = [
    "error", "failed", "not found", "unavailable", "sorry", "could not find", "couldn't find", "unable to find",
    "ich konnte keine", "ich konnte nicht", "ich konnte leider", "konnte ich keine", "konnte ich nicht",
    "konnte ich dazu", "leider kann ich", "leider habe ich", "leider gibt es keine", "leider liegen",
    "tut mir leid", "entschuldigung", "nicht gefunden", "nicht verfügbar", "keine informationen",
]
_UNCERTAINTY_INDICATORS = [
    "might", "maybe", "possibly", "unclear", "unsure",
    "möglicherweise", "vielleicht", "eventuell", "unklar", "unsicher",
]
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
