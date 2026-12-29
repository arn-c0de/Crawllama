"""
Constants for the memory store package.
"""

from datetime import datetime

# Security Configuration
DEFAULT_PER_USER_LIMIT = 100  # Max entries per user per category
DEFAULT_GLOBAL_LIMIT = 1000   # Max total entries per category
DEFAULT_USER_ID = "anonymous"  # Default user ID if none provided

CATEGORIES = ['emails', 'phones', 'ips', 'usernames', 'domains', 'notes']


def now_iso() -> str:
    """Timestamp for stored entries: naive local time, ISO 8601 (the stored format)."""
    return datetime.now().isoformat()


def find_email_entry(data: dict, email: str) -> dict | None:
    """Stored entry for *email* (already normalized) in *data*, or None."""
    return next((e for e in data['emails'] if e['value'] == email), None)
