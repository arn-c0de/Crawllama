"""Phone analysis when the optional phonenumbers library is missing or rejects the number."""
import pytest

from core.osint.phone_intel import PhoneIntelligence


@pytest.fixture
def basic():
    """PhoneIntelligence as it runs without the phonenumbers library."""
    intel = PhoneIntelligence()
    intel.has_phonenumbers = False
    return intel


def test_basic_analysis_validates_length_and_names_the_country(basic):
    result = basic.analyze_phone("+49 (151) 1234-5678")
    assert result["valid"] is True and result["formatted"] == "+4915112345678"
    assert result["country"] == "Germany" and result["carrier"] is None and result["type"] == "unknown"
    assert result["confidence"] == pytest.approx(0.6)  # valid + country; no carrier or line type


@pytest.mark.parametrize("phone", ["12345", "+49 151 1234 5678 9012 3456", "call me", ""])
def test_basic_analysis_rejects_numbers_of_impossible_length(basic, phone):
    result = basic.analyze_phone(phone)
    assert result["valid"] is False and result["formatted"] is None and result["confidence"] == 0


def test_unknown_prefix_falls_back_to_the_given_region(basic):
    assert basic.analyze_phone("+39 06 1234567", region="IT")["country"] == "Region: IT"
    unknown = basic.analyze_phone("+39 06 1234567")
    assert unknown["valid"] is True and unknown["country"] is None
    assert unknown["confidence"] == pytest.approx(0.4)


@pytest.mark.parametrize("phone,expected", [
    ("+49 151 12345678", ["015112345678", "+49 151 12345678", "0151 12345678", "4915112345678"]),
    ("+44 20 7946 0958", ["02079460958", "+44 20 7946 0958", "442079460958"]),
    ("+48 22 123 45 67", ["221234567", "+48 22 123 4567"]),
    ("+33 1 42 86 82 00", ["0142868200", "+33 1 42 86 82 00"]),
    ("+1 202 555 0100", ["(202) 555-0100", "202-555-0100", "202.555.0100", "12025550100"]),
    ("2025550100", ["+12025550100", "(202) 555-0100"]),
])
def test_search_spellings_of_international_numbers(basic, phone, expected):
    variations = basic.generate_variations(phone)
    assert variations[0] == phone  # the spelling the user typed is searched first
    assert set(expected) <= set(variations)
    assert len(variations) == len(set(variations)) and all(variations)


def test_national_number_uses_the_given_region_not_a_guess(basic):
    variations = basic.generate_variations("07700 900123", "gb")
    assert "+447700900123" in variations and not any(v.startswith("+49") for v in variations)
    assert "+33 1 42 86 82 00" in basic.generate_variations("01 42 86 82 00", "FR")
    # a region without own formats adds nothing invented
    assert basic.generate_variations("06 1234567", "IT") == ["06 1234567", "061234567"]


@pytest.mark.parametrize("phone", ["030 1234567 ext. 12", "030 1234567 x12", "030 1234567 #12"])
def test_extension_is_not_part_of_the_dialled_number(basic, phone):
    assert "+49301234567" in basic.generate_variations(phone, "DE")


def test_number_the_library_rejects_still_gets_plain_spellings():
    intel = PhoneIntelligence()
    if not intel.has_phonenumbers:
        pytest.skip("phonenumbers not installed")
    result = intel.analyze_phone("+49 1")
    assert result["valid"] is False and result["confidence"] == 0
    assert result["variations"][:2] == ["+49 1", "+491"] and "01" in result["variations"]


def test_unparseable_input_is_invalid_not_an_error():
    result = PhoneIntelligence().analyze_phone("+++")
    assert result["valid"] is False and result["formatted"] is None


@pytest.mark.parametrize("phone,country,formatted", [
    ("030 90120000", "Germany", "+49 30 90120000"),
    ("0049 30 90120000", "Germany", "+49 30 90120000"),   # international prefix written as 00
    ("020 7946 0958", "United Kingdom", "+44 20 7946 0958"),
    ("01 42 86 82 00", "France", "+33 1 42 86 82 00"),
    ("202-456-1111", "United States", "+1 202-456-1111"),
])
def test_country_of_a_national_number_is_detected_without_a_region(phone, country, formatted):
    intel = PhoneIntelligence()
    if not intel.has_phonenumbers:
        pytest.skip("phonenumbers not installed")
    result = intel.analyze_phone(phone)
    assert (result["valid"], result["country"], result["formatted"]) == (True, country, formatted)
    assert formatted in result["variations"][:3]  # among the spellings that are searched


def test_national_number_that_fits_no_country_is_invalid():
    intel = PhoneIntelligence()
    if not intel.has_phonenumbers:
        pytest.skip("phonenumbers not installed")
    result = intel.analyze_phone("0000000")
    assert result["valid"] is False and result["country"] is None and result["confidence"] == 0
