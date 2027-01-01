"""The phone lookup tables load with the first analysis, not with the module."""
import subprocess
import sys
from pathlib import Path

import pytest

SCRIPT = """
import sys
from core.osint.phone_intel import PhoneIntelligence
heavy = {"phonenumbers.geocoder", "phonenumbers.carrier"}
assert not heavy & set(sys.modules), "loaded too early"
result = PhoneIntelligence().analyze_phone("+49 30 12345678")
assert heavy <= set(sys.modules)
assert result["valid"] and result["country"] == "Germany", result
assert result["location"] == "Berlin", result
"""


def test_geocoder_is_loaded_by_the_first_analysis():
    pytest.importorskip("phonenumbers")
    root = Path(__file__).resolve().parents[2]
    run = subprocess.run([sys.executable, "-c", SCRIPT], cwd=root, capture_output=True, text=True, timeout=50)
    assert run.returncode == 0, run.stderr
