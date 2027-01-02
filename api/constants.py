"""Shared limits and validation constants for the API layer.

These are plain, import-time constants with no runtime/global state, so they
can be imported freely by models, validators and endpoints without creating
import cycles.
"""
import re

from core.memory.constants import BY_NAME, DEFAULT_PER_USER_LIMIT

# ----- Request size limits -----
MAX_REQUEST_BODY_BYTES = 128 * 1024
# PDF and Word files, only at the one route that converts them
MAX_DOCUMENT_FILE_BYTES = 25 * 1024 * 1024
MAX_QUERY_LENGTH = 5000  # Maximum query length
MAX_MEMORY_ENTRIES = DEFAULT_PER_USER_LIMIT  # Maximum memory entries per category and user

# ----- Plugin name validation (path-traversal hardening) -----
MAX_PLUGIN_NAME_LENGTH = 50
PLUGIN_NAME_PATTERN = re.compile(r'^[a-zA-Z0-9_-]+$')
DANGEROUS_PLUGIN_NAME_PATTERNS = ("..", "/", "\\", "\0", "%")
FORBIDDEN_PLUGIN_NAMES = frozenset({
    ".", "..", "__init__", "config", "secret", "secrets",
    "env", ".env", "password", "key", "token",
    "con", "prn", "aux", "nul",  # Windows reserved names
    "com1", "com2", "lpt1", "lpt2",  # Windows reserved names
})

# ----- Memory categories: accepted spelling -> singular store category -----
MEMORY_CATEGORY_SINGULAR = {name: spec.singular for name, spec in BY_NAME.items()}
VALID_MEMORY_CATEGORIES = frozenset(MEMORY_CATEGORY_SINGULAR)
