"""Phone Number Intelligence Module for OSINT.

Provides:
- Phone number validation
- Format normalization
- Country/region detection
- Carrier lookup (with phonenumbers library)
- Number type identification
- Format variations
"""

import logging
import re

from core.osint._common import weighted_confidence
from utils.validators import sanitize_for_logging

logger = logging.getLogger("crawllama")

# Try to import phonenumbers library (optional)
try:
    import phonenumbers
    PHONENUMBERS_AVAILABLE = True
    logger.info("phonenumbers library available")
except ImportError:
    PHONENUMBERS_AVAILABLE = False
    logger.warning("phonenumbers library not installed - using basic functionality")

# Dialing prefix -> country for the basic (library-free) analysis, tried in order
_BASIC_COUNTRY_PREFIXES = (
    ('+49', 'Germany'),
    ('+1', 'USA/Canada'),
    ('+44', 'UK'),
    ('+33', 'France'),
)

# Regions tried, in priority order, for a 0-prefixed (European national) number
_NATIONAL_FORMAT_REGIONS = (
    'DE',  # Germany: 030, 040, 089, mobile 015x, 016x, 017x
    'GB',  # UK: 020 (London), 011x, mobile 07xxx
    'PL',  # Poland: 022 (Warsaw), mobile starting with 5,6,7,8
    'FR',  # France: 01-05 (landline), 06-07 (mobile)
    'IT',  # Italy: 02 (Milan), 06 (Rome), mobile 3xx
    'ES',  # Spain: 91 (Madrid), 93 (Barcelona), mobile 6x, 7x
    'AT',  # Austria: 01 (Vienna), mobile 06xx
    'CH',  # Switzerland: 0xx area codes, mobile 07x
    'NL',  # Netherlands: 020 (Amsterdam), mobile 06
    'BE',  # Belgium: 02 (Brussels), mobile 04xx
)

# phonenumbers.PhoneNumberType values -> our type names
_NUMBER_TYPE_NAMES = {
    0: 'fixed_line',
    1: 'mobile',
    2: 'fixed_line_or_mobile',
    3: 'toll_free',
    4: 'premium_rate',
    5: 'shared_cost',
    6: 'voip',
    7: 'personal_number',
    8: 'pager',
    9: 'uan',
    10: 'voicemail',
    -1: 'unknown'
}


class PhoneIntelligence:
    """Phone number OSINT capabilities."""

    def __init__(self):
        """Initialize phone intelligence."""
        self.has_phonenumbers = PHONENUMBERS_AVAILABLE
        logger.info("Phone Intelligence initialized")  # lgtm[py/clear-text-logging-sensitive-data] - Details omitted

    def analyze_phone(self, phone: str, region: str | None = None) -> dict:
        """
        Comprehensive phone number analysis.

        Args:
            phone: Phone number (any format)
            region: Country code (e.g., 'DE', 'US') for parsing

        Returns:
            Dictionary with analysis results:
            {
                'input': str,
                'valid': bool,
                'formatted': str,
                'country': str,
                'region': str,
                'carrier': str,
                'type': str,  # mobile/fixed/voip/unknown
                'variations': List[str],
                'confidence': float
            }

        Example:
            >>> intel = PhoneIntelligence()
            >>> result = intel.analyze_phone('+49 151 12345678')
            >>> result['valid']
            True
            >>> result['country']
            'Germany'
        """
        # Sanitize phone number for logging (mask digits)
        logger.info(f"Analyzing phone: {sanitize_for_logging(phone, 'generic')}")


        if self.has_phonenumbers:
            # Use phonenumbers library for full analysis
            results = self._analyze_with_library(phone, region)
        else:
            # Basic analysis without library
            results = self._analyze_basic(phone, region)

        # Generate variations
        results['variations'] = self.generate_variations(phone, region)

        # Calculate confidence
        results['confidence'] = self._calculate_confidence(results)

        logger.info(f"Phone analysis complete: {sanitize_for_logging(phone, 'generic')} (confidence: {results['confidence']:.2f})")
        return results

    @staticmethod
    def _empty_result(phone: str, region: str | None) -> dict:
        """Result skeleton for a number that has not (yet) been validated."""
        return {
            'input': phone,
            'valid': False,
            'formatted': None,
            'country': None,
            'location': None,
            'region': region,
            'carrier': None,
            'type': 'unknown',
            'variations': [],
            'confidence': 0.0
        }

    def _analyze_with_library(self, phone: str, region: str | None = None) -> dict:
        """
        Analyze phone number using phonenumbers library.

        Args:
            phone: Phone number
            region: Region code

        Returns:
            Analysis dict
        """
        results = self._empty_result(phone, region)
        region = region.upper() if region else None  # phonenumbers rejects "de"

        try:
            # Loaded on first use: their lookup tables take about half a second
            from phonenumbers import carrier, geocoder

            # Auto-detect region for national format numbers
            parse_region = region
            normalized = self._normalize_phone(phone)

            if not parse_region and not normalized.startswith('+'):
                # Try to detect country from national format
                parse_region = self._detect_region(normalized)
                if parse_region:
                    logger.debug(f"Auto-detected region {parse_region} for number")

            # Parse number
            # Parse the normalized form: it turns "0049 ..." into "+49 ...",
            # which phonenumbers cannot read from the raw input without a region.
            dial_string = re.sub(r"^00", "+", phone.strip())
            parsed = phonenumbers.parse(dial_string, parse_region)

            # Validate
            results['valid'] = phonenumbers.is_valid_number(parsed)

            if not results['valid']:
                logger.warning(f"Invalid phone number: {sanitize_for_logging(phone, 'generic')}")
                return results

            # Format in international format
            results['formatted'] = phonenumbers.format_number(
                parsed,
                phonenumbers.PhoneNumberFormat.INTERNATIONAL
            )

            # Get country/location
            results['country'] = (
                geocoder.country_name_for_number(parsed, 'en')
                or geocoder.region_code_for_number(parsed)  # e.g. toll-free numbers
            )
            # The area of a landline; for other numbers only the country again
            area = geocoder.description_for_number(parsed, 'en')
            results['location'] = area if area and area != results['country'] else None

            # Get carrier
            results['carrier'] = carrier.name_for_number(parsed, 'en')

            # Get number type
            num_type = phonenumbers.number_type(parsed)
            results['type'] = self._type_to_string(num_type)

            logger.debug(f"Phone analysis: {results['country']} - {results['carrier']}")

        except phonenumbers.NumberParseException as e:
            logger.error(f"Phone parse error: {e}")
        except Exception as e:
            logger.error(f"Phone analysis error: {e}")

        return results

    def _analyze_basic(self, phone: str, region: str | None = None) -> dict:
        """
        Basic phone analysis without phonenumbers library.

        Args:
            phone: Phone number
            region: Region code (used for context)

        Returns:
            Basic analysis dict
        """
        results = self._empty_result(phone, region)

        # Normalize (remove spaces, dashes, parentheses)
        normalized = self._normalize_phone(phone)

        # Basic validation: must have 7-15 digits
        if re.match(r'^\+?\d{7,15}$', normalized):
            results['valid'] = True
            results['formatted'] = normalized

            # Try to detect country from prefix
            country = next(
                (name for prefix, name in _BASIC_COUNTRY_PREFIXES if normalized.startswith(prefix)), None
            )
            if country:
                results['country'] = country
            elif region:
                results['country'] = f"Region: {region}"

            logger.info(f"Basic phone validation: {sanitize_for_logging(normalized, 'generic')}")
        else:
            logger.warning(f"Invalid phone format: {sanitize_for_logging(phone, 'generic')}")

        return results

    def _detect_region(self, normalized: str) -> str | None:
        """
        Auto-detect country region from national format number.

        Args:
            normalized: Normalized phone number

        Returns:
            Region code (e.g., 'DE', 'US', 'GB') or None

        Note:
            This tries multiple common regions and validates the number.
            Priority order: DE, GB, US, PL, FR, IT, ES, AT, CH
        """
        # Numbers starting with 0 (European national format)
        if normalized.startswith('0') and not normalized.startswith('00'):
            for region in _NATIONAL_FORMAT_REGIONS:
                try:
                    parsed = phonenumbers.parse(normalized, region)
                    if phonenumbers.is_valid_number(parsed):
                        logger.debug(f"Number validated for region {region}")
                        return region
                except Exception as e:
                    logger.debug(f"Failed to parse phone number for region {region}: {e}")
                    continue

        # Numbers without leading 0 (could be US/CA or other formats)
        elif normalized.isdigit() and len(normalized) == 10:
            # Likely US/Canada 10-digit format
            try:
                parsed = phonenumbers.parse(normalized, 'US')
                if phonenumbers.is_valid_number(parsed):
                    logger.debug("Number validated for region US")
                    return 'US'
            except Exception as e:
                logger.debug(f"Failed to parse 10-digit number as US format: {e}")

        logger.debug("Could not auto-detect region")
        return None

    def _normalize_phone(self, phone: str) -> str:
        """
        Normalize phone number to digits only (keep +).

        Args:
            phone: Phone number

        Returns:
            Normalized phone number

        Example:
            >>> intel = PhoneIntelligence()
            >>> intel._normalize_phone('(030) 123-4567')
            '0301234567'
        """
        # Remove everything except digits and +
        main_number = re.split(r"\s*(?:ext(?:ension)?\.?|x|#)\s*\d+\s*$", phone, flags=re.I)[0]
        normalized = re.sub(r'[^\d+]', '', main_number)
        # "0049..." is the international dialing prefix for "+49..."
        if normalized.startswith('00'):
            normalized = '+' + normalized[2:]
        return normalized

    def _type_to_string(self, num_type: int) -> str:
        """
        Convert phonenumbers type enum to string.

        Args:
            num_type: phonenumbers number type enum

        Returns:
            Type string
        """
        return _NUMBER_TYPE_NAMES.get(num_type, 'unknown')

    def generate_variations(self, phone: str, region: str | None = None) -> list[str]:
        """
        Generate phone number format variations.

        Args:
            phone: Phone number
            region: Country code for numbers in national format

        Returns:
            List of format variations, the most common spellings first
            (callers search the web for the first few only)

        Example:
            >>> intel = PhoneIntelligence()
            >>> variations = intel.generate_variations('+49 151 12345678')
            >>> len(variations) > 1
            True
        """
        normalized = self._normalize_phone(phone)
        variations = self._standard_variations(phone, normalized, region)
        if variations:
            return variations
        variations = [phone, normalized]

        # Remove country code variants
        if normalized.startswith('+'):
            # International format
            variations.append(normalized)
            # Without +
            variations.append(normalized[1:])

        # Country-specific formats (order matters: first matching country wins;
        # ambiguous 0-prefixed national numbers default to German formats)
        # A national number ("0...") is ambiguous: use the given region, or the
        # one phonenumbers validates it for. The length heuristics below sent
        # every 10+ digit national number down the German branch, so a UK
        # "07700 900123" became "+497700900123".
        national_region = None
        if not normalized.startswith('+'):
            national_region = (region or '').upper() or (
                self._detect_region(normalized) if self.has_phonenumbers else None
            )
        builders = {
            'DE': self._german_variations, 'GB': self._uk_variations,
            'PL': self._polish_variations, 'US': self._us_variations,
            'CA': self._us_variations, 'FR': self._french_variations,
        }
        if national_region:
            builder = builders.get(national_region)
            if builder:
                variations.extend(builder(normalized))
        elif normalized.startswith('+49') or (normalized.startswith('0') and len(normalized) >= 10):
            variations.extend(self._german_variations(normalized))
        elif normalized.startswith('+44') or (normalized.startswith('0') and len(normalized) == 11):
            variations.extend(self._uk_variations(normalized))
        elif normalized.startswith('+48') or (normalized.startswith('0') and len(normalized) == 9):
            variations.extend(self._polish_variations(normalized))
        elif normalized.startswith('+1') or (len(normalized) == 10 and normalized[0] != '0'):
            variations.extend(self._us_variations(normalized))
        elif normalized.startswith('+33'):
            variations.extend(self._french_variations(normalized))

        variations = [v for v in dict.fromkeys(variations) if v]

        logger.debug(f"Generated {len(variations)} phone variations")
        return variations

    def _standard_variations(self, phone: str, normalized: str, region: str | None) -> list[str]:
        """Spellings of a valid number as phonenumbers formats them, else [].

        Area codes differ in length, so only the library groups digits correctly.
        """
        if not self.has_phonenumbers:
            return []
        if not normalized.startswith('+'):
            region = region.upper() if region else self._detect_region(normalized)
        try:
            parsed = phonenumbers.parse(normalized, region)
        except phonenumbers.NumberParseException:
            return []
        if not phonenumbers.is_valid_number(parsed):
            return []

        formats = phonenumbers.PhoneNumberFormat
        national = phonenumbers.format_number(parsed, formats.NATIONAL)
        e164 = phonenumbers.format_number(parsed, formats.E164)
        variations = [
            national,
            phonenumbers.format_number(parsed, formats.INTERNATIONAL),
            e164,
            phone,
            re.sub(r'\D', '', national),
            e164[1:],
        ]
        if parsed.country_code == 1:
            variations.extend(self._us_variations(e164))
        return list(dict.fromkeys(variations))

    @staticmethod
    def _german_variations(normalized: str) -> list[str]:
        """German format variations (+49 international and 0-prefixed national)."""
        if not normalized.startswith('+49'):
            # Already national format (0xxx)
            return [f"+49{normalized[1:]}"]

        # Replace +49 with 0
        variations = [f"0{normalized[3:]}"]
        # With spaces: +49 151 12345678
        if len(normalized) >= 12:
            variations.append(f"+49 {normalized[3:6]} {normalized[6:]}")
            variations.append(f"0{normalized[3:6]} {normalized[6:]}")
        return variations

    @staticmethod
    def _uk_variations(normalized: str) -> list[str]:
        """UK format variations (+44 international and 0-prefixed national)."""
        if not normalized.startswith('+44'):
            # Already national format
            return [f"+44{normalized[1:]}"]

        return [
            # Replace +44 with 0
            f"0{normalized[3:]}",
            # With spaces: +44 20 7946 0958
            f"+44 {normalized[3:5]} {normalized[5:9]} {normalized[9:]}",
        ]

    @staticmethod
    def _polish_variations(normalized: str) -> list[str]:
        """Polish format variations (+48 international and national)."""
        if not normalized.startswith('+48'):
            return [f"+48{normalized}"]

        return [
            normalized[3:],
            f"+48 {normalized[3:5]} {normalized[5:8]} {normalized[8:]}",
        ]

    @staticmethod
    def _us_variations(normalized: str) -> list[str]:
        """USA/Canada format variations (+1 international and 10-digit national)."""
        variations: list[str] = []

        if normalized.startswith('+1') and len(normalized) == 12:
            area, exchange, number = normalized[2:5], normalized[5:8], normalized[8:]
        elif len(normalized) == 10:
            area, exchange, number = normalized[0:3], normalized[3:6], normalized[6:]
            variations.append(f"+1{normalized}")
        else:
            return variations

        if area and exchange and number:
            variations.append(f"({area}) {exchange}-{number}")
            variations.append(f"{area}-{exchange}-{number}")
            variations.append(f"{area}.{exchange}.{number}")
        return variations

    @staticmethod
    def _french_variations(normalized: str) -> list[str]:
        """French format variations (+33 international and 0-prefixed national)."""
        if normalized.startswith("0"):
            normalized = "+33" + normalized[1:]
        # Replace +33 with 0
        variations = [f"0{normalized[3:]}"]
        # French format: +33 1 42 86 82 00
        if len(normalized) >= 12:
            variations.append(f"+33 {normalized[3]} {normalized[4:6]} {normalized[6:8]} {normalized[8:10]} {normalized[10:]}")
        return variations

    def _calculate_confidence(self, results: dict) -> float:
        """
        Calculate confidence score for phone analysis.

        Args:
            results: Analysis results dict

        Returns:
            Confidence score (0.0 - 1.0)
        """
        return weighted_confidence([
            (results['valid'], 0.4),
            (results['country'], 0.2),
            (results['carrier'], 0.2),           # only with phonenumbers library
            (results['type'] != 'unknown', 0.2),
        ])

    def search_phone_online(self, phone: str, max_results: int = 5) -> list[dict]:
        """
        Search for phone number across online sources.

        Args:
            phone: Phone number
            max_results: Maximum results

        Returns:
            List of found mentions

        Note:
            Placeholder for future implementation
        """
        logger.info(f"Searching online for phone: {sanitize_for_logging(phone, 'generic')}")

        # Placeholder - would search:
        # - Various phone lookup services
        # - Social media (if public)
        # - Business directories
        # - Respecting rate limits and privacy laws

        logger.warning("Phone online search not yet implemented")
        return []
