"""Sentence splitting of the hallucination detector."""
import pytest

from core.hallu.detector import HallucinationDetector


@pytest.mark.parametrize(("text", "claims"), [
    ("Berlin has 3.7 million inhabitants today. Short.", ["Berlin has 3.7 million inhabitants today"]),
    ("The company was founded in 1998. It now employs 1.200.000 people in 2024!",
     ["The company was founded in 1998", "It now employs 1.200.000 people in 2024"]),
    ("The tower was finished in 1889...The bridge was finished in 1937",
     ["The tower was finished in 1889", "The bridge was finished in 1937"]),
])
def test_numbers_stay_in_one_claim(text, claims):
    detector = HallucinationDetector({"fact_checking_enabled": False})
    assert detector._extract_factual_claims(text) == claims


def test_sentence_count_ignores_decimal_points():
    detector = HallucinationDetector({"fact_checking_enabled": False})
    assert detector._analyze_basic_quality("It costs 3.50 euros. It weighs 1.2 kg.")["sentence_count"] == 2
