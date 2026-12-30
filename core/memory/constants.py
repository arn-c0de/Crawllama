"""
Constants for the memory store package.
"""

from dataclasses import dataclass
from datetime import datetime

# Security Configuration
DEFAULT_PER_USER_LIMIT = 100  # Max entries per user per category
DEFAULT_GLOBAL_LIMIT = 1000   # Max total entries per category
DEFAULT_USER_ID = "anonymous"  # Default user ID if none provided


@dataclass(frozen=True)
class MemoryCategory:
    """Canonical spellings and the allowed methods on MemoryStore."""

    singular: str
    plural: str
    remember: str
    recall: str
    forget: str
    entry_key: str = "value"


_CATEGORIES = (
    MemoryCategory("email", "emails", "remember_email", "get_all_emails", "forget_email"),
    MemoryCategory("phone", "phones", "remember_phone", "get_all_phones", "forget_phone"),
    MemoryCategory("ip", "ips", "remember_ip", "get_all_ips", "forget_ip"),
    MemoryCategory("username", "usernames", "remember_username", "get_all_usernames", "forget_username"),
    MemoryCategory("domain", "domains", "remember_domain", "get_all_domains", "forget_domain"),
    MemoryCategory("note", "notes", "add_note", "get_all_notes", "forget_note", "text"),
)
BY_SINGULAR = {item.singular: item for item in _CATEGORIES}
BY_PLURAL = {item.plural: item for item in _CATEGORIES}
BY_NAME = {**BY_SINGULAR, **BY_PLURAL}
CATEGORIES = list(BY_PLURAL)


def now_iso() -> str:
    """Timestamp for stored entries: naive local time, ISO 8601 (the stored format)."""
    return datetime.now().isoformat()


def find_email_entry(data: dict, email: str) -> dict | None:
    """Stored entry for *email* (already normalized) in *data*, or None."""
    return next((e for e in data['emails'] if e['value'] == email), None)
