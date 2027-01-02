"""Privacy utilities for redacting sensitive data in logs and outputs.

This module provides functions to redact or sanitize sensitive information
like coordinates, personal identifiers, and other private data before
logging or displaying to users.
"""

import re


def redact_coordinates(lat: float, lon: float, precision: int = 2) -> tuple[str, str]:
    """Redact coordinates to lower precision for privacy.
    
    Reduces coordinate precision to prevent exact location tracking while
    still providing general location information.
    
    Args:
        lat: Latitude (decimal degrees)
        lon: Longitude (decimal degrees)
        precision: Decimal places to keep (default 2 = ~1.1km precision)
                  0 = ~111km, 1 = ~11km, 2 = ~1.1km, 3 = ~110m
    
    Returns:
        Tuple of (redacted_lat, redacted_lon) as strings with asterisk indicator
        
    Examples:
        >>> redact_coordinates(51.5074, -0.1278)
        ('51.51*', '-0.13*')
        >>> redact_coordinates(51.5074, -0.1278, precision=1)
        ('51.5*', '-0.1*')
    """
    return (f"{lat:.{precision}f}*", f"{lon:.{precision}f}*")


def redact_ip_address(ip: str, keep_prefix: bool = True) -> str:
    """Redact IP address for privacy.
    
    Args:
        ip: IP address (IPv4 or IPv6)
        keep_prefix: If True, keep first segment for general location
        
    Returns:
        Redacted IP address
        
    Examples:
        >>> redact_ip_address("192.168.1.100")
        '192.xxx.xxx.xxx'
        >>> redact_ip_address("192.168.1.100", keep_prefix=False)
        'xxx.xxx.xxx.xxx'
    """
    if ':' in ip:  # IPv6
        parts = ip.split(':')
        if keep_prefix and len(parts) > 1:
            return f"{parts[0]}:****:****"
        return "****:****:****"
    # IPv4
    parts = ip.split('.')
    if keep_prefix and len(parts) == 4:
        return f"{parts[0]}.xxx.xxx.xxx"
    return "xxx.xxx.xxx.xxx"


def redact_email(email: str) -> str:
    """Redact email address for privacy.
    
    Args:
        email: Email address
        
    Returns:
        Redacted email (shows first char and domain)
        
    Examples:
        >>> redact_email("john.doe@example.com")
        'j***@example.com'
    """
    if '@' not in email:
        return "***@***.***"
    
    local, domain = email.split('@', 1)
    if len(local) > 1:
        return f"{local[0]}***@{domain}"
    return f"***@{domain}"


def redact_phone_number(phone: str) -> str:
    """Redact phone number for privacy.
    
    Args:
        phone: Phone number
        
    Returns:
        Redacted phone (shows the country calling code if present, nothing else)
        
    Examples:
        >>> redact_phone_number("+1-555-123-4567")
        '+1-***-***-****'
        >>> redact_phone_number("555-123-4567")
        '***-***-****'
    """
    # Keep country code if present (+XX)
    country_code = _country_calling_code(phone)
    if country_code:
        return f"+{country_code}-***-***-****"

    return "***-***-****"


def _country_calling_code(phone: str) -> str | None:
    """The country calling code of "+..." and nothing behind it, or None.

    The code has one to three digits and "+493090120000" has no separator, so
    the first three digits ("493") showed one digit of the area code.
    """
    match = re.match(r'\+([1-9]\d{0,2})(\d?)', phone)
    if not match:
        return None
    digits, more = match.groups()
    try:
        from phonenumbers import COUNTRY_CODE_TO_REGION_CODE
    except ImportError:
        # Without the table only a separator shows where the code ends
        return None if more else digits
    # Calling codes are prefix-free: at most one length matches
    return next(
        (digits[:length] for length in range(1, len(digits) + 1)
         if int(digits[:length]) in COUNTRY_CODE_TO_REGION_CODE),
        None,
    )
