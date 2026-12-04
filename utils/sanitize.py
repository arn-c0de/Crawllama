"""Input, LLM-output and log sanitization helpers."""
import logging
import re
from urllib.parse import unquote_plus, urlsplit, urlunsplit

logger = logging.getLogger("crawllama")

# Dangerous patterns to detect in LLM outputs
DANGEROUS_PATTERNS = [
    r"eval\s*\(",
    r"exec\s*\(",
    r"__import__",
    r"<script[^>]*>",
    r"javascript:",
    r"\bon\w+\s*=",  # Event handlers like onclick=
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
        r"javascript:",
        r"\bon\w+\s*=",
        r"eval\(",
        r"exec\(",
        r"__import__"
    ]

    # Only a tag opening before the last closing bracket can form markup.
    # Bound the scan once instead of searching for ">" from each opening.
    last_close = sanitized.rfind(">")
    if last_close >= 0 and re.search(r"</?[a-z][\w:-]*\b", sanitized[:last_close], re.IGNORECASE):
        raise ValueError("Query contains forbidden markup")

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
    while ".." in sanitized:  # "..." left ".", a directory
        sanitized = sanitized.replace("..", "")
    sanitized = sanitized.strip().lstrip(".")

    if not sanitized:
        sanitized = "unnamed_file"

    return sanitized


_SECRET_QUERY_PARTS = (
    "key", "token", "secret", "password", "pwd", "pass", "auth", "credential",
    "private", "session", "sid", "jwt", "signature",
)


def sanitize_url_for_logging(url: str) -> str:
    """Mask URL credentials while preserving the spelling and order of ordinary query fields."""
    try:
        parts = urlsplit(url)
        netloc = parts.netloc
        if "@" in netloc:
            # Keep the host verbatim, including IPv6 brackets and the port.
            netloc = "***@" + netloc.rsplit("@", 1)[1]

        fields = parts.query.split("&")
        for index, field in enumerate(fields):
            name, separator, _ = field.partition("=")
            decoded_name = unquote_plus(name).lower()
            if separator and any(part in decoded_name for part in _SECRET_QUERY_PARTS):
                fields[index] = name + "=***REDACTED***"

        query = "&".join(fields)
        if netloc == parts.netloc and query == parts.query and not parts.fragment:
            return url
        fragment = "***REDACTED***" if parts.fragment else ""
        return urlunsplit((parts.scheme, netloc, parts.path, query, fragment))
    except ValueError:
        # Parser errors can include the rejected input.
        logger.debug("Failed to parse URL for redaction")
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
            return f"{username[:1]}***@{domain[:1]}***"  # "@x.de": no IndexError
        return f"{value[0]}***"
    elif value_type == 'user_id':
        # For user IDs, show first 3 chars
        return f"{value[:3]}***"
    else:
        # Generic: show first 3 chars
        return f"{value[:3]}***"


_URL_SCHEME_CHARS = frozenset("abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789+.-")
_URL_LIST_SEPARATOR = re.compile(r"[,;](?=[A-Za-z][A-Za-z0-9+.\-]*://)")
_URL_REST = re.compile(r'[^\s<>"]+')


def redact_urls_in_text(message: str) -> str:
    """Mask URL credentials in config strings and diagnostic messages.

    URLs are found by locating "://" and reading the scheme backwards from
    there, so the scan is linear in the message length (a regex that starts
    the scheme at every position is quadratic on long letter runs).
    """
    # A config value can hold several endpoints without intervening whitespace.
    # Split only before another scheme: commas in ordinary URL fields are data.
    boundaries = iter(_URL_LIST_SEPARATOR.finditer(message))
    boundary = next(boundaries, None)
    parts = []
    last = 0
    for sep in re.finditer("://", message):
        sep_pos = sep.start()
        if sep_pos < last:
            continue  # inside a URL already redacted
        start = sep_pos
        while start > last and message[start - 1] in _URL_SCHEME_CHARS:
            start -= 1
        if start == sep_pos or not message[start].isascii() or not message[start].isalpha():
            continue
        if start == last and start > 0 and message[start - 1] in _URL_SCHEME_CHARS:
            continue
        while boundary is not None and boundary.start() < sep.end():
            boundary = next(boundaries, None)
        limit = boundary.start() if boundary is not None else len(message)
        rest = _URL_REST.match(message, sep.end(), limit)
        if rest is None:
            continue
        parts.append(message[last:start])
        end = rest.end()
        if start > 0 and message[start - 1] == "'" and message[end - 1] == "'":
            end -= 1
        parts.append(sanitize_url_for_logging(message[start:end]))
        last = end
    parts.append(message[last:])
    return "".join(parts)


def sanitize_exception_message(message: str) -> str:
    return redact_urls_in_text(message)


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
