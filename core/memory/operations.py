"""
CRUD operations mixin for the memory store.
Handles remember/forget/get/clear/search for all data categories.
"""

import ipaddress
import re
from datetime import datetime
from typing import Any

from utils.logger import Logger
from utils.patterns import digits_only

from .constants import CATEGORIES, DEFAULT_USER_ID

logger = Logger.get(__name__)

# --- Input-validation caps (anti memory-poisoning / prompt-bloat) -----------
# Untrusted content (crawled pages / search results) can reach these methods via
# the "remember those" context-store path, so every stored value is validated:
# size-capped, control-char/marker-rejected, and format-checked before persisting.
MAX_EMAIL_LEN = 254
MAX_PHONE_LEN = 32
MAX_IP_LEN = 45
MAX_USERNAME_LEN = 64
MAX_DOMAIN_LEN = 253
MAX_NOTE_LEN = 4096
MAX_CATEGORY_LEN = 64

_CTRL_CHARS_RE = re.compile(r"[\x00-\x1f\x7f]")
_CTRL_CHARS_ALLOW_WS_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")
# Digits with phone separators only ("040 822268", "+49 (40) 82-22-68").
_PHONE_QUERY_RE = re.compile(r"[\d\s+()/.-]+")


def _validate_memory_value(value: str, label: str, max_len: int, allow_newlines: bool = False) -> str:
    """Validate an untrusted value before persisting it; raise ValueError if unsafe.

    Rejects non-strings, empty values, oversized values (token-exhaustion /
    store bloat), control characters, and any attempt to embed the reserved
    ``[EXTERNAL_WEB_CONTENT_*]`` trust-boundary marker.
    """
    if not isinstance(value, str):
        raise ValueError(f"Invalid {label}: must be a string")
    stripped = value.strip()
    if not stripped:
        raise ValueError(f"Invalid {label}: empty value")
    if len(stripped) > max_len:
        raise ValueError(f"Invalid {label}: exceeds maximum length ({max_len})")
    ctrl_re = _CTRL_CHARS_ALLOW_WS_RE if allow_newlines else _CTRL_CHARS_RE
    if ctrl_re.search(stripped):
        raise ValueError(f"Invalid {label}: contains control characters")
    if "external_web_content_" in stripped.lower():
        raise ValueError(f"Invalid {label}: contains reserved trust-boundary marker")
    return stripped


def _canonical_ip(ip: str) -> str:
    """Canonical text form of an IP address (raises ValueError if malformed).

    "2001:DB8::1" and "2001:db8:0::1" become one entry, so lookups and
    forget_ip find what remember_ip stored.
    """
    return str(ipaddress.ip_address(ip))


def _ip_matches(stored: str, canonical: str) -> bool:
    try:
        return _canonical_ip(stored) == canonical
    except ValueError:
        return stored == canonical


class OperationsMixin:
    """Mixin providing all CRUD operations for memory categories."""

    @staticmethod
    def _new_entry(value: str, user_id: str, metadata: dict | None, **extra) -> dict:
        """Build a stored entry for one of the value categories (emails, phones, ...)."""
        return {
            'value': value,
            **extra,
            'added_at': datetime.now().isoformat(),
            'user_id': user_id,
            'metadata': metadata or {},
        }

    def _store_entry(self, category: str, entry: dict) -> None:
        """Append *entry* to *category* and persist the store."""
        self.data[category].append(entry)
        self._save()

    def _store_if_new(self, category: str, entry: dict, user_id: str, is_duplicate=None) -> bool:
        """Store *entry* unless *category* already holds it; True if stored.

        Duplicates are detected by ``is_duplicate(existing)`` (default: equal
        ``value``). Quotas are enforced only for new entries and may raise.
        """
        if is_duplicate is None:
            def is_duplicate(existing):
                return existing['value'] == entry['value']
        if any(is_duplicate(e) for e in self.data[category]):
            return False
        self._enforce_quotas(category, user_id)
        self._store_entry(category, entry)
        return True

    def remember_email(self, email: str, metadata: dict | None = None, user_id: str = DEFAULT_USER_ID) -> bool:
        """
        Remember an email address.

        Args:
            email: Email address to remember
            metadata: Optional metadata (source, timestamp, etc.)
            user_id: User identifier for quota tracking

        Returns:
            True if added, False if already exists or quota exceeded

        Raises:
            ValueError: If the value is invalid or a quota is exceeded
        """
        # Validate the (possibly untrusted) value before anything else
        email = _validate_memory_value(email, "email", MAX_EMAIL_LEN)
        if "@" not in email or "." not in email.split("@")[-1]:
            raise ValueError("Invalid email: not a valid address")

        entry = self._new_entry(email.lower().strip(), user_id, metadata)

        # Sanitize email for logging to prevent sensitive data exposure
        sanitized_email = self._sanitize_email_for_logging(email)

        # Check if already exists
        existing_entry = next((e for e in self.data['emails'] if e['value'] == entry['value']), None)
        if existing_entry:
            # Update metadata if provided
            if metadata:
                existing_entry['metadata'].update(metadata)
                existing_entry['last_updated'] = datetime.now().isoformat()
                self._save()
                logger.info(f"Updated email metadata: {sanitized_email}")
            else:
                logger.info(f"Email {sanitized_email} already in memory")
            return False

        self._enforce_quotas('emails', user_id)

        self._store_entry('emails', entry)
        logger.info(f"Remembered email: {sanitized_email} (user: {user_id})")
        return True

    def remember_phone(self, phone: str, metadata: dict | None = None, user_id: str = DEFAULT_USER_ID) -> bool:
        """
        Remember a phone number.

        Args:
            phone: Phone number to remember
            metadata: Optional metadata (country, type, etc.)
            user_id: User identifier for quota tracking

        Returns:
            True if added, False if already exists or quota exceeded

        Raises:
            ValueError: If the value is invalid or a quota is exceeded
        """
        phone = _validate_memory_value(phone, "phone", MAX_PHONE_LEN)
        if sum(c.isdigit() for c in phone) < 6:
            raise ValueError("Invalid phone: too few digits")

        # Normalize phone for storage and duplicate detection
        normalized_phone = self._normalize_phone(phone)

        # Keep the original format for reference next to the normalized value
        entry = self._new_entry(normalized_phone, user_id, metadata, original=phone.strip())

        # Sanitize phone for logging
        sanitized_phone = self._sanitize_phone_for_logging(phone)

        # Compare normalized values to detect duplicates
        if not self._store_if_new(
            'phones', entry, user_id,
            lambda p: self._normalize_phone(p['value']) == normalized_phone,
        ):
            logger.info(f"Phone {sanitized_phone} already in memory")
            return False
        logger.info(f"Remembered phone: {sanitized_phone} (user: {user_id})")
        return True

    def remember_ip(self, ip: str, metadata: dict | None = None, user_id: str = DEFAULT_USER_ID) -> bool:
        """
        Remember an IP address.

        Args:
            ip: IP address to remember
            metadata: Optional metadata (location, ISP, etc.)
            user_id: User identifier for quota tracking

        Returns:
            True if added, False if already exists or quota exceeded

        Raises:
            ValueError: If the value is invalid or a quota is exceeded
        """
        ip = _validate_memory_value(ip, "IP", MAX_IP_LEN)
        ip = _canonical_ip(ip)  # raises ValueError on a malformed address

        entry = self._new_entry(ip, user_id, metadata)

        if not self._store_if_new('ips', entry, user_id, lambda item: _ip_matches(item['value'], ip)):
            logger.info(f"IP {ip} already in memory")
            return False
        logger.info(f"Remembered IP: {ip} (user: {user_id})")
        return True

    def remember_username(self, username: str, metadata: dict | None = None, user_id: str = DEFAULT_USER_ID) -> bool:
        """
        Remember a username.

        Args:
            username: Username to remember
            metadata: Optional metadata (platforms, etc.)
            user_id: User identifier for quota tracking

        Returns:
            True if added, False if already exists or quota exceeded

        Raises:
            ValueError: If the value is invalid or a quota is exceeded
        """
        username = _validate_memory_value(username, "username", MAX_USERNAME_LEN)

        entry = self._new_entry(username.strip(), user_id, metadata)

        if not self._store_if_new('usernames', entry, user_id):
            logger.info(f"Username {username} already in memory")
            return False
        logger.info(f"Remembered username: {username} (user: {user_id})")
        return True

    def remember_domain(self, domain: str, metadata: dict | None = None, user_id: str = DEFAULT_USER_ID) -> bool:
        """
        Remember a domain.

        Args:
            domain: Domain to remember
            metadata: Optional metadata
            user_id: User identifier for quota tracking

        Returns:
            True if added, False if already exists or quota exceeded

        Raises:
            ValueError: If the value is invalid or a quota is exceeded
        """
        domain = _validate_memory_value(domain, "domain", MAX_DOMAIN_LEN)
        if "." not in domain or " " in domain:
            raise ValueError("Invalid domain")

        entry = self._new_entry(domain.lower().strip(), user_id, metadata)

        if not self._store_if_new('domains', entry, user_id):
            logger.info("Domain already in memory")  # lgtm[py/clear-text-logging-sensitive-data] - Domain content is not logged to avoid leaking data
            return False
        logger.info("Remembered domain (user redacted)")  # lgtm[py/clear-text-logging-sensitive-data] - User identifiers are not logged
        return True

    def add_note(self, note: str, category: str | None = None, user_id: str = DEFAULT_USER_ID, metadata: dict | None = None) -> bool:
        """
        Add a custom note.

        Args:
            note: Note text
            category: Optional category/tag
            user_id: User identifier for quota tracking
            metadata: Optional metadata dict

        Returns:
            True on success

        Raises:
            ValueError: If the value is invalid or a quota is exceeded
        """
        note = _validate_memory_value(note, "note", MAX_NOTE_LEN, allow_newlines=True)
        if category is not None:
            category = _validate_memory_value(category, "category", MAX_CATEGORY_LEN)

        self._enforce_quotas('notes', user_id)

        entry = {
            'text': note,
            'category': category,
            'user_id': user_id,
            'added_at': datetime.now().isoformat()
        }

        if metadata:
            entry['metadata'] = metadata

        self._store_entry('notes', entry)
        # Note bodies may contain PII/sensitive content — log only length, not text.
        logger.info(f"Added note ({len(note)} chars, category: {category}, user: {user_id})")
        return True

    def _remove_matching(self, category: str, matches) -> bool:
        """Drop every entry of *category* for which ``matches(entry)`` is true.

        Saves and returns True if anything was removed. Callers log the
        removal themselves, so each decides how much of the value to show.
        """
        entries = self.data[category]
        kept = [e for e in entries if not matches(e)]
        if len(kept) == len(entries):
            return False
        self.data[category] = kept
        self._save()
        return True

    def forget_email(self, email: str) -> bool:
        """Remove an email from memory."""
        email = email.lower().strip()
        if not self._remove_matching('emails', lambda e: e['value'] == email):
            return False
        logger.info(f"Forgot email: {self._sanitize_email_for_logging(email)}")
        return True

    def forget_phone(self, phone: str) -> bool:
        """Remove a phone from memory."""
        phone = phone.strip()
        normalized_phone = self._normalize_phone(phone)
        if not self._remove_matching(
            'phones', lambda p: self._normalize_phone(p['value']) == normalized_phone
        ):
            return False
        logger.info(f"Forgot phone: {self._sanitize_phone_for_logging(phone)}")
        return True

    def forget_ip(self, ip: str) -> bool:
        """Remove an IP from memory."""
        ip = ip.strip()
        try:
            ip = _canonical_ip(ip)
        except ValueError:
            pass  # not an address: only an identical stored value can match
        if not self._remove_matching('ips', lambda item: _ip_matches(item['value'], ip)):
            return False
        logger.info(f"Forgot IP: {ip}")
        return True

    def forget_username(self, username: str) -> bool:
        """Remove a username from memory."""
        username = username.strip()
        if not self._remove_matching('usernames', lambda u: u['value'] == username):
            return False
        logger.info(f"Forgot username: {username}")
        return True

    def forget_domain(self, domain: str) -> bool:
        """Remove a domain from memory."""
        domain = domain.lower().strip()
        if not self._remove_matching('domains', lambda d: d['value'] == domain):
            return False
        logger.info("Forgot domain (value redacted)")  # lgtm[py/clear-text-logging-sensitive-data]
        return True

    def forget_note(self, note: str) -> bool:
        """Remove a note from memory by exact text match."""
        note = note.strip()
        if not self._remove_matching('notes', lambda n: n['text'] == note):
            return False
        # Note bodies may contain PII/sensitive content — do not log the text.
        logger.info("Forgot note (text redacted)")
        return True

    def clear_all(self) -> bool:
        """Clear all memory data."""
        created_at = self.data.get('created_at')
        self.data = self._default_data()
        self.data['created_at'] = created_at
        self._save()
        logger.info("Cleared all memory")
        return True

    def clear_category(self, category: str) -> bool:
        """
        Clear specific category.

        Args:
            category: 'emails', 'phones', 'ips', 'usernames', 'domains', or 'notes'
                (singular forms such as 'email' are accepted and normalized)

        Returns:
            True on success
        """
        # Accept singular category names (e.g. 'domain') by mapping them to the
        # plural keys actually used in ``self.data``.
        if category not in self.data and f"{category}s" in self.data:
            category = f"{category}s"
        if category in self.data and isinstance(self.data[category], list):
            self.data[category] = []
            self._save()
            logger.info("Cleared category: %s", category)  # lgtm[py/log-injection] - parameterized logging; false positive
            return True
        return False

    def get_all(self) -> dict[str, Any]:
        """
        Get all memory data.

        Returns:
            The full data dictionary
        """
        return self.data

    def get_all_emails(self) -> list[dict]:
        """Get all remembered emails with breach information."""
        return self.data.get('emails', [])

    def get_all_phones(self) -> list[dict]:
        """Get all remembered phones."""
        return self.data.get('phones', [])

    def get_all_ips(self) -> list[dict]:
        """Get all remembered IPs."""
        return self.data.get('ips', [])

    def get_all_usernames(self) -> list[dict]:
        """Get all remembered usernames."""
        return self.data.get('usernames', [])

    def get_all_domains(self) -> list[dict]:
        """Get all remembered domains."""
        return self.data.get('domains', [])

    def get_all_notes(self) -> list[dict]:
        """Get all notes."""
        return self.data.get('notes', [])

    def get_summary(self) -> dict[str, Any]:
        """
        Get summary statistics.

        Returns:
            Dictionary with counts and metadata
        """
        summary: dict[str, Any] = {
            category: len(self.data.get(category, [])) for category in CATEGORIES
        }
        summary['created_at'] = self.data.get('created_at')
        summary['last_updated'] = self.data.get('last_updated')
        summary['total_entries'] = sum(summary[category] for category in CATEGORIES)
        return summary

    def search(self, query: str) -> dict[str, list[dict]]:
        """
        Search across all categories.

        Args:
            query: Search term

        Returns:
            Dictionary with matching entries per category
        """
        query = query.lower()
        results: dict[str, list[dict]] = {category: [] for category in CATEGORIES}

        for email in self.data.get('emails', []):
            if query in email['value'].lower():
                results['emails'].append(email)

        # Phones are stored normalized ("+49408222680"): also compare digits, with
        # the national trunk "0" dropped, so "040 822268" finds the number.
        # Only for a phone-shaped query: a year ("2024") or the digits in
        # "user123@x.de" are not a phone number.
        query_digits = digits_only(query).lstrip('0')
        phone_shaped = bool(_PHONE_QUERY_RE.fullmatch(query.strip())) and len(query_digits) >= 5
        for phone in self.data.get('phones', []):
            if (
                query in phone['value']
                or query in str(phone.get('original', '')).lower()
                or (phone_shaped and query_digits in digits_only(phone['value']))
            ):
                results['phones'].append(phone)

        # IPs are stored canonical ("2001:db8::1"): compare the query in the
        # same form, so "2001:DB8:0:0::1" or upper-case hex still finds it.
        try:
            ip_query = _canonical_ip(query.strip())
        except ValueError:
            ip_query = None
        for ip in self.data.get('ips', []):
            if query in ip['value'].lower() or (ip_query and _ip_matches(ip['value'], ip_query)):
                results['ips'].append(ip)

        for username in self.data.get('usernames', []):
            if query in username['value'].lower():
                results['usernames'].append(username)

        for domain in self.data.get('domains', []):
            if query in domain['value'].lower():
                results['domains'].append(domain)

        for note in self.data.get('notes', []):
            if query in note['text'].lower() or (note.get('category') and query in note['category'].lower()):
                results['notes'].append(note)

        return results
