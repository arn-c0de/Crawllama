"""Input and log sanitization helpers."""
import logging
import re
from urllib.parse import unquote_plus, urlsplit, urlunsplit

logger = logging.getLogger("crawllama")

# Query patterns rejected by validate_query (logs and returns False)
_VALIDATE_QUERY_PATTERNS = (
    r"<script",
    r"javascript:",
    r"eval\(",
    r"exec\(",
)

# sanitize_query is stricter (raises ValueError): it also rejects these
_SANITIZE_QUERY_PATTERNS = (
    *_VALIDATE_QUERY_PATTERNS,
    r"\bon\w+\s*=",
    r"__import__",
)


def _first_match(patterns: tuple[str, ...], text: str) -> str | None:
    """The first of *patterns* found in *text* (case-insensitive), else None."""
    # re caches the compiled patterns; the source string is what gets reported
    return next((pattern for pattern in patterns if re.search(pattern, text, re.IGNORECASE)), None)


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

    pattern = _first_match(_VALIDATE_QUERY_PATTERNS, query)
    if pattern is not None:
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

    # Only a tag opening before the last closing bracket can form markup.
    # Bound the scan once instead of searching for ">" from each opening.
    last_close = sanitized.rfind(">")
    if last_close >= 0 and re.search(r"</?[a-z][\w:-]*\b", sanitized[:last_close], re.IGNORECASE):
        raise ValueError("Query contains forbidden markup")

    pattern = _first_match(_SANITIZE_QUERY_PATTERNS, sanitized)
    if pattern is not None:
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
# Also as the end of a run-together name: apikey, authtoken, phpsessid
_SECRET_NAME_ENDINGS = ("key", "token", "secret", "password", "passwd", "credentials", "sessionid", "sessid")
_SECRET_QUERY_NAMES = frozenset({"code", "sig", "state"})
_NAME_WORD = re.compile(r"[a-z0-9]+")
_MAX_SHARED_URL_CHARS = 8192
_URL_PARAMETER_SEPARATOR = re.compile(r"([&;])")
_FRAGMENT_PARAMETER_SEPARATOR = re.compile(r"([&;?])")


def _is_secret_name(name: str) -> bool:
    """Whether a parameter name says its value is a secret.

    Whole words of the name count, not letters inside one: ``auth`` and
    ``api_key`` are secrets, ``author``, ``keyword`` and ``sidebar`` are not,
    or an ordinary link would no longer lead to its page.
    """
    return name in _SECRET_QUERY_NAMES or any(
        word in _SECRET_QUERY_PARTS or word.endswith(_SECRET_NAME_ENDINGS) for word in _NAME_WORD.findall(name)
    )


def _redact_url_parameters(value: str, separator: re.Pattern[str]) -> str:
    fields = separator.split(value)
    for index in range(0, len(fields), 2):
        name, equals, _ = fields[index].partition("=")
        decoded_name = unquote_plus(name).strip().lower()
        if equals and _is_secret_name(decoded_name):
            fields[index] = name + "=***REDACTED***"
    return "".join(fields)


def sanitize_url_for_logging(url: str) -> str:
    """Mask URL credentials while preserving the spelling and order of ordinary query fields."""
    return _sanitize_url(url, for_sharing=False)


def sanitize_url_for_reference(url: str) -> str:
    """Keep the destination and ordinary anchors, without credentials or known secret parameters."""
    return _sanitize_url(url, for_sharing=True)


def _sanitize_url(url: str, *, for_sharing: bool) -> str:
    if for_sharing and len(url) > _MAX_SHARED_URL_CHARS:
        return "[URL omitted]"
    try:
        parts = urlsplit(url)
        netloc = parts.netloc
        if "@" in netloc:
            # Keep the host verbatim, including IPv6 brackets and the port.
            netloc = ("" if for_sharing else "***@") + netloc.rsplit("@", 1)[1]
        query = _redact_url_parameters(parts.query, _URL_PARAMETER_SEPARATOR) if parts.query else ""
        fragment = parts.fragment
        if fragment:
            fragment = (
                _redact_url_parameters(fragment, _FRAGMENT_PARAMETER_SEPARATOR) if for_sharing else "***REDACTED***"
            )
        if (netloc, query, fragment) == (parts.netloc, parts.query, parts.fragment):
            return url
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

    if value_type == 'email':
        # For emails, show first char of username and domain
        if '@' in value:
            username, domain = value.split('@', 1)
            return f"{username[:1]}***@{domain[:1]}***"  # "@x.de": no IndexError
        return f"{value[0]}***"

    # Domains, user IDs and generic values: show first 3 chars
    return f"{value[:3]}***"


_URL_SCHEME_CHARS = frozenset("abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789+.-")
_URL_LIST_SEPARATOR = re.compile(r"[,;](?=[A-Za-z][A-Za-z0-9+.\-]*://)")
_URL_REST = re.compile(r'[^\s<>"]+')


def redact_urls_in_text(message: str, *, for_sharing: bool = False) -> str:
    """Mask URL credentials in text for logs, prompts or export.

    URLs are found by locating "://" and reading the scheme backwards from
    there, so the scan is linear in the message length (a regex that starts
    the scheme at every position is quadratic on long letter runs).
    """
    if "://" not in message:
        return message
    sanitize_url = sanitize_url_for_reference if for_sharing else sanitize_url_for_logging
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
        if start > 0:
            opening = message[start - 1]
            closing = message[end - 1]
            # A quote or, in shared text, a bracket around the URL is not part of it
            if (opening in ("'", "\x60") and closing == opening) or (for_sharing and opening == "(" and closing == ")"):
                end -= 1
        parts.append(sanitize_url(message[start:end]))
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
