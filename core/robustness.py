"""Robustness utilities for error handling, retries, and timeouts."""
import functools
import logging
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from threading import Lock
from typing import Any

logger = logging.getLogger("crawllama")

# Longest user query the agent accepts; sanitize_query() cuts longer input.
MAX_QUERY_LENGTH = 5000


class RobustnessError(Exception):
    """Base exception for robustness-related errors."""


class RetryError(RobustnessError):
    """Raised when all retries are exhausted."""


def retry_on_failure(
    max_retries: int = 3,
    delay: float = 1.0,
    backoff: float = 2.0,
    exceptions: tuple[type[Exception], ...] = (Exception,)
) -> Callable:
    """
    Decorator to retry a function on failure with exponential backoff.

    Args:
        max_retries: Maximum number of retry attempts
        delay: Initial delay between retries in seconds
        backoff: Backoff multiplier (delay *= backoff after each retry)
        exceptions: Tuple of exceptions to catch and retry on

    Returns:
        Decorated function

    Example:
        @retry_on_failure(max_retries=3, delay=1.0)
        def unstable_function():
            # May fail occasionally
            pass
    """
    def decorator(func: Callable) -> Callable:
        @functools.wraps(func)
        def wrapper(*args, **kwargs) -> Any:
            current_delay = delay
            last_exception = None

            for attempt in range(max_retries + 1):
                try:
                    return func(*args, **kwargs)
                except exceptions as e:
                    last_exception = e
                    if attempt < max_retries:
                        logger.warning(
                            f"{func.__name__} failed (attempt {attempt + 1}/{max_retries}): {e}. "
                            f"Retrying in {current_delay:.1f}s..."
                        )
                        time.sleep(current_delay)
                        current_delay *= backoff
                    else:
                        logger.error(
                            f"{func.__name__} failed after {max_retries} retries: {e}"
                        )

            raise RetryError(
                f"Failed after {max_retries} retries: {last_exception}"
            ) from last_exception

        return wrapper
    return decorator


def safe_execute(
    func: Callable,
    *args,
    default: Any = None,
    log_error: bool = True,
    **kwargs
) -> tuple[bool, Any]:
    """
    Safely execute a function and return success status and result.

    Args:
        func: Function to execute
        *args: Positional arguments for func
        default: Default return value if function fails
        log_error: Whether to log errors
        **kwargs: Keyword arguments for func

    Returns:
        Tuple of (success: bool, result: Any)
        - If successful: (True, function_result)
        - If failed: (False, default_value)

    Example:
        success, result = safe_execute(risky_function, arg1, arg2, default="N/A")
        if success:
            print(f"Result: {result}")
        else:
            print(f"Failed, using default: {result}")
    """
    try:
        result = func(*args, **kwargs)
        return True, result
    except Exception as e:
        if log_error:
            # partial objects and other callables have no __name__; the error
            # path itself must never raise.
            name = getattr(func, "__name__", type(func).__name__)
            logger.error(f"safe_execute failed for {name}: {e}")
        return False, default


def validate_input(
    value: Any,
    min_length: int | None = None,
    max_length: int | None = None,
    allowed_types: tuple[type, ...] | None = None,
    not_empty: bool = True
) -> tuple[bool, str | None]:
    """
    Validate input value against criteria.

    Args:
        value: Value to validate
        min_length: Minimum length (for strings/lists)
        max_length: Maximum length (for strings/lists)
        allowed_types: Tuple of allowed types
        not_empty: Whether value must not be empty

    Returns:
        Tuple of (is_valid: bool, error_message: Optional[str])

    Example:
        is_valid, error = validate_input(user_query, min_length=1, max_length=1000)
        if not is_valid:
            return f"Invalid input: {error}"
    """
    # Type check
    if allowed_types and not isinstance(value, allowed_types):
        return False, f"Invalid type: expected {allowed_types}, got {type(value)}"

    # Empty check
    if not_empty:
        if value is None:
            return False, "Value cannot be None"
        if isinstance(value, (str, list, dict)) and len(value) == 0:
            return False, "Value cannot be empty"
        if isinstance(value, str) and not value.strip():
            return False, "Value cannot be blank"

    # Length checks
    if hasattr(value, '__len__'):
        length = len(value)
        if min_length is not None and length < min_length:
            return False, f"Value too short: minimum {min_length} characters"
        if max_length is not None and length > max_length:
            return False, f"Value too long: maximum {max_length} characters"

    return True, None


def normalize_query_text(query: str) -> str:
    """Normalize whitespace and nulls identically before routing and answering."""
    return " ".join(query.replace("\x00", "").split())


def sanitize_query(query: str) -> str:
    """
    Sanitize user query to prevent issues.

    Args:
        query: Raw user query

    Returns:
        Sanitized query

    Example:
        clean_query = sanitize_query(user_input)
    """
    if not query or not isinstance(query, str):
        return ""

    query = normalize_query_text(query)

    # Trim to reasonable length
    if len(query) > MAX_QUERY_LENGTH:
        logger.warning(f"Query truncated from {len(query)} to {MAX_QUERY_LENGTH} characters")
        query = query[:MAX_QUERY_LENGTH]

    return query.strip()


@dataclass
class _RegisteredCheck:
    """Each registration owns its cache and synchronizes only its own callers."""

    func: Callable[[], bool]
    cache_seconds: float
    lock: Lock = field(default_factory=Lock)
    expires_at: float = 0.0
    result: bool = False

    def run(self) -> bool:
        with self.lock:
            if time.monotonic() >= self.expires_at:
                try:
                    self.result = bool(self.func())
                except Exception as exc:
                    logger.warning("Health probe failed (%s)", type(exc).__name__)
                    self.result = False
                self.expires_at = time.monotonic() + self.cache_seconds
            return self.result


class HealthCheck:
    """Keep probes independent across components and agent replacements."""

    def __init__(self):
        self._lock = Lock()
        self._checks: dict[str, _RegisteredCheck] = {}

    def register_check(self, name: str, check_func: Callable[[], bool], cache_seconds: int = 60) -> None:
        with self._lock:
            self._checks[name] = _RegisteredCheck(check_func, cache_seconds)

    def unregister_check(self, name: str, *, owner: object) -> None:
        """A retired agent must never remove its successor's health check."""
        with self._lock:
            check = self._checks.get(name)
            if check is not None and getattr(check.func, "__self__", None) is owner:
                del self._checks[name]

    def is_healthy(self, name: str) -> bool:
        with self._lock:
            check = self._checks.get(name)
        if check is None:
            logger.warning("Health check '%s' not registered", name)
            return False
        return check.run()

    def get_status(self) -> dict[str, bool]:
        with self._lock:
            checks = self._checks.copy()
        return {name: check.run() for name, check in checks.items()}


# Global health checker instance
health_checker = HealthCheck()


def log_performance(func: Callable) -> Callable:
    """
    Decorator to log function execution time.

    Args:
        func: Function to monitor

    Returns:
        Decorated function

    Example:
        @log_performance
        def slow_function():
            time.sleep(2)
    """
    @functools.wraps(func)
    def wrapper(*args, **kwargs) -> Any:
        start_time = time.time()
        try:
            result = func(*args, **kwargs)
            elapsed = time.time() - start_time
            logger.debug(f"{func.__name__} completed in {elapsed:.2f}s")
            return result
        except Exception as e:
            elapsed = time.time() - start_time
            logger.error(f"{func.__name__} failed after {elapsed:.2f}s: {e}")
            raise

    return wrapper
