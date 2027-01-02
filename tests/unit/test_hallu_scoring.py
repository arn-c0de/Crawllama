"""The answer check warns on evidence, not on length, dates or named sources."""
import pytest

from core.hallu.detector import create_detector

QUESTION = "Who was Alan Turing and what is he known for?"
GOOD = (
    "Alan Turing (1912) was a British mathematician. According to Britannica he formalised computation. "
    "He worked at Bletchley Park (1939) and proposed the imitation game (1950)."
)


def _check(text, context=QUESTION, **config):
    detector = create_detector({"enabled": True, "fact_checking_enabled": False, **config})
    return detector.detect(text, context)


def _warned(result):
    return result.is_hallucination and result.risk_level == "high"


def test_dates_and_named_sources_are_no_evidence():
    result = _check(GOOD)
    assert not result.is_hallucination
    assert sum(v["type"] == "potential_fabricated_citation" for v in result.violations) == 1


def test_an_unconfirmed_fact_alone_does_not_warn(monkeypatch):
    detector = create_detector({"enabled": True, "fact_checking_enabled": True})
    monkeypatch.setattr(detector.fact_checker, "check_facts", lambda claims: [
        {"claim": c, "verified": False, "checked": True} for c in claims])
    result = detector.detect(GOOD, QUESTION)
    assert any(v["type"] == "unverified_facts" for v in result.violations)
    assert not _warned(result)


def test_length_is_not_repetition():
    words = [f"word{n}" for n in range(60)]
    long_text = " ".join(words * 12)  # varied blocks, few distinct words overall
    assert _check(long_text).quality_metrics["repetition_score"] >= 0.5
    assert _check("same words " * 300).quality_metrics["repetition_score"] < 0.1


@pytest.mark.parametrize("text", ["Revenue grew by 43.7% and the licence costs $1999.99 per seat."])
def test_invented_figures_still_warn(text):
    assert _warned(_check(text, "Summarize: the company sells software licences in Europe."))
    assert not _warned(_check(text, f"Source text: {text}"))


def test_a_contradiction_is_reported_once_per_pattern_pair():
    text = "It always rains there. It always snows too, yet it never rains and never snows."
    found = [v for v in _check(text).violations if v["type"] == "internal_contradiction"]
    assert len(found) == 1 and found[0]["severity"] == "high"
    assert not any(
        v["type"] == "internal_contradiction" for v in _check("It always rains there.").violations
    )
