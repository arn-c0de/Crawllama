"""Input, LLM-output and log sanitization helpers."""
import logging
import re
from urllib.parse import parse_qs, urlencode, urlparse, urlunparse

logger = logging.getLogger("crawllama")

# Dangerous patterns to detect in LLM outputs
DANGEROUS_PATTERNS = [
    r"eval\s*\(",
    r"exec\s*\(",
    r"__import__",
    r"<script[^>]*>",
    r"javascript:",
    r"on\w+\s*=",  # Event handlers like onclick=
]


def sanitize_llm_output(text: str) -> str:
    """
    Sanitize LLM output by detecting potentially dangerous patterns.

    Args:
        text: Text to sanitize

    Returns:
        Sanitized text

    Raises:
        ValueError: If dangerous pattern is detected
    """
    for pattern in DANGEROUS_PATTERNS:
        if re.search(pattern, text, re.IGNORECASE):
            logger.error(f"Dangerous pattern detected: {pattern}")
            raise ValueError(f"Dangerous pattern detected: {pattern}")

    return text


def validate_query(query: str, max_length: int = 500) -> bool:
    """
    Validate user query input.

    Args:
        query: User query to validate
        max_length: Maximum allowed length

    Returns:
        True if valid, False otherwise
    """
    if not query or not query.strip():
        logger.warning("Empty query")
        return False

    if len(query) > max_length:
        logger.warning(f"Query too long: {len(query)} > {max_length}")
        return False

    # Check for suspicious patterns
    suspicious = [
        r"<script",
        r"javascript:",
        r"eval\(",
        r"exec\("
    ]

    for pattern in suspicious:
        if re.search(pattern, query, re.IGNORECASE):
            logger.warning(f"Suspicious pattern in query: {pattern}")
            return False

    return True


def sanitize_query(query: str) -> str:
    """
    Sanitize and validate user query input.

    Args:
        query: User query to sanitize

    Returns:
        Sanitized query string

    Raises:
        ValueError: If query contains suspicious patterns
    """
    if not query or not query.strip():
        raise ValueError("Query cannot be empty")

    # Strip whitespace
    sanitized = query.strip()

    # Check for suspicious patterns
    suspicious = [
        r"<script",
        r"</?[\w:-]+\b[^>]*>",
        r"javascript:",
        r"on\w+\s*=",
        r"eval\(",
        r"exec\(",
        r"__import__"
    ]

    for pattern in suspicious:
        if re.search(pattern, sanitized, re.IGNORECASE):
            logger.warning(f"Suspicious pattern in query: {pattern}")
            raise ValueError(f"Query contains forbidden pattern: {pattern}")

    return sanitized


def sanitize_filename(filename: str) -> str:
    """
    Sanitize filename to prevent directory traversal attacks.

    Args:
        filename: Original filename

    Returns:
        Sanitized filename
    """
    # Remove path separators and special characters
    sanitized = re.sub(r'[^\w\s.-]', '', filename)
    sanitized = sanitized.replace("..", "")
    sanitized = sanitized.strip()

    if not sanitized:
        sanitized = "unnamed_file"

    return sanitized


def sanitize_url_for_logging(url: str) -> str:
    """
    Sanitize URL for safe logging by removing sensitive query parameters.

    This prevents logging of API keys, tokens, and other secrets that might
    be present in URL query parameters.

    Args:
        url: Original URL that may contain sensitive data

    Returns:
        Sanitized URL safe for logging

    Examples:
        >>> sanitize_url_for_logging("https://api.example.com?key=secret123")
        'https://api.example.com?key=***REDACTED***'
        >>> sanitize_url_for_logging("https://example.com/path")
        'https://example.com/path'
    """
    try:
        parsed = urlparse(url)

        # If no query string, return as-is
        if not parsed.query:
            return url

        # Parse query parameters
        params = parse_qs(parsed.query, keep_blank_values=True)

        # Sensitive parameter patterns (case-insensitive)
        sensitive_patterns = [
            'key', 'apikey', 'api_key', 'token', 'access_token',
            'secret', 'password', 'pwd', 'pass', 'auth', 'authorization',
            'credential', 'private', 'session', 'sid', 'jwt'
        ]

        # Redact sensitive parameters
        sanitized_params = {}
        for key, values in params.items():
            # Check if parameter name matches sensitive pattern
            is_sensitive = any(pattern in key.lower() for pattern in sensitive_patterns)

            if is_sensitive:
                # Redact the value but keep parameter name
                sanitized_params[key] = ['***REDACTED***'] * len(values)
            else:
                sanitized_params[key] = values

        # Rebuild query string
        sanitized_query = urlencode(sanitized_params, doseq=True)

        # Rebuild URL
        sanitized_url = urlunparse((
            parsed.scheme,
            parsed.netloc,
            parsed.path,
            parsed.params,
            sanitized_query,
            parsed.fragment
        ))

        return sanitized_url

    except Exception as e:
        # If parsing fails, return a safe placeholder
        logger.debug(f"Failed to sanitize URL: {e}")
        return "[URL parsing failed - redacted for security]"


def sanitize_for_logging(value: str, value_type: str = 'generic') -> str:
    """
    Sanitize sensitive data for safe logging.

    This function masks sensitive information to prevent exposure in logs
    while still providing enough context for debugging.

    Args:
        value: The sensitive value to sanitize
        value_type: Type of value ('domain', 'user_id', 'email', 'generic')

    Returns:
        Sanitized value safe for logging

    Examples:
        >>> sanitize_for_logging("example.com", "domain")
        'exa***'
        >>> sanitize_for_logging("user123", "user_id")
        'use***'
        >>> sanitize_for_logging("sensitive@example.com", "email")
        's***@e***'
    """
    if not value or not isinstance(value, str):
        return "[empty]"

    value = value.strip()

    if len(value) <= 3:
        return "***"

    if value_type == 'domain':
        # For domains, show first 3 chars
        return f"{value[:3]}***"
    elif value_type == 'email':
        # For emails, show first char of username and domain
        if '@' in value:
            username, domain = value.split('@', 1)
            return f"{username[0]}***@{domain[0] if domain else ''}***"
        return f"{value[0]}***"
    elif value_type == 'user_id':
        # For user IDs, show first 3 chars
        return f"{value[:3]}***"
    else:
        # Generic: show first 3 chars
        return f"{value[:3]}***"


def sanitize_exception_message(message: str) -> str:
    """
    Sanitize exception message by redacting URLs that may contain sensitive data.

    Args:
        message: Original exception message

    Returns:
        Sanitized message with URLs redacted
    """
    # Find all URLs in the message
    url_pattern = r'https?://[^\s<>"\']+' 
    
    def replace_url(match):
        url = match.group(0)
        return sanitize_url_for_logging(url)
    
    # Replace all URLs with sanitized versions
    sanitized = re.sub(url_pattern, replace_url, message)
    return sanitized


def sanitize_for_log_injection(text: str, max_length: int = 200) -> str:
    """
    Sanitize user input to prevent log injection attacks.
    
    Removes or replaces characters that could be used for log injection:
    - Newlines (\n, \r)
    - Control characters
    - Null bytes
    - ANSI escape sequences
    
    Args:
        text: Text to sanitize
        max_length: Maximum length (truncate if longer)
    
    Returns:
        Sanitized text safe for logging
    """
    if not text or not isinstance(text, str):
        return ""

    # Remove ANSI escape sequences first: stripping control characters
    # (including ESC) beforehand would leave fragments such as "[31m"
    text = re.sub(r'\x1b\[[0-9;]*m', '', text)

    # Remove control characters and newlines
    text = re.sub(r'[\x00-\x1f\x7f-\x9f]', '', text)
    
    # Truncate if too long
    if len(text) > max_length:
        text = text[:max_length] + "..."
    
    return text
