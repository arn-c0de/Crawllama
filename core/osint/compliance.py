"""OSINT Compliance and Terms of Use Module.

Ensures OSINT operations comply with:
- Legal requirements
- Ethical guidelines
- Rate limiting
- Audit logging
- Privacy protection
"""

import json
import logging
import re
import sqlite3
import time
from collections import Counter
from contextlib import closing, contextmanager
from contextvars import ContextVar
from datetime import datetime
from pathlib import Path

from utils.private_files import chmod_quietly, create_owner_only
from utils.secure_hash import hmac_sha256_hex

logger = logging.getLogger("crawllama")


def _hash_query(query: str) -> str:
    """Return a keyed HMAC digest of a query.

    Audit logs must remain useful for correlating repeated lookups without
    persisting the raw PII (email/phone/IP/username) on disk. A plain SHA-256
    of an email or phone number is trivially reversible by dictionary attack,
    so the digest is keyed with the application secret.
    """
    return hmac_sha256_hex(query or "")


# Sliding window of the per-user rate limits
_RATE_WINDOW_SECONDS = 3600
# Limit of a query type without a configured one
_DEFAULT_RATE_LIMIT = 100
# Requests per hour and user; overridden by config["osint"]["<type>_limit"]
_DEFAULT_LIMITS = {'email_search': 50, 'phone_search': 50, 'general_osint': 100}

# Audit and usage logs of the OSINT subsystem (breach source queries included)
OSINT_LOG_DIR = "data/osint_logs"

_api_quota_owner: ContextVar[str | None] = ContextVar("osint_api_quota_owner", default=None)


@contextmanager
def use_osint_principal(principal_id: str):
    """Scope usage records to the API caller without storing their raw identifier."""
    token = _api_quota_owner.set("api:" + hmac_sha256_hex(principal_id))
    try:
        yield
    finally:
        _api_quota_owner.reset(token)


def _create_owner_only(path: Path) -> None:
    """Create *path* readable by its owner only (it records who queried what).

    SQLite keeps the permissions of an existing database file, and its
    journal files copy them, so the file is created before SQLite opens it.
    """
    create_owner_only(path)
    chmod_quietly(path)


class OSINTCompliance:
    """Ensure OSINT operations comply with laws and ethical standards."""

    def __init__(self, log_dir: str = OSINT_LOG_DIR, config: dict | None = None):
        """
        Initialize compliance module.

        Args:
            log_dir: Directory for audit logs
            config: Configuration dictionary (optional)
        """
        self.log_dir = Path(log_dir)
        self.log_dir.mkdir(parents=True, exist_ok=True)

        # Get limits from config or use defaults
        osint_config = config.get("osint", {}) if config else {}

        # Rate limiting: requests per hour per user
        self.rate_limits = {
            query_type: osint_config.get(f'{query_type}_limit', default)
            for query_type, default in _DEFAULT_LIMITS.items()
        }

        self.rate_db = self.log_dir / "rate_limits.sqlite3"
        _create_owner_only(self.rate_db)
        with closing(sqlite3.connect(self.rate_db)) as db:
            db.execute("CREATE TABLE IF NOT EXISTS requests "
                       "(user_id TEXT, query_type TEXT, requested_at REAL)")
            db.execute("CREATE INDEX IF NOT EXISTS requests_user_type "
                       "ON requests(user_id, query_type, requested_at)")

        # Blacklisted patterns (privacy-invasive queries)
        self.blacklist_patterns = [
            'password', 'hack', 'crack', 'exploit',
            'stalk', 'spy', 'surveillance'
        ]

        # Terms accepted status
        self.terms_file = self.log_dir / "terms_accepted.json"
        self.terms_accepted = self._load_terms_status()

        logger.info(f"OSINT Compliance initialized (log_dir: {log_dir})")

    def check_terms_accepted(self, user_id: str = "default") -> bool:
        """
        Check if user has accepted terms of use.

        Args:
            user_id: User identifier

        Returns:
            True if terms accepted
        """
        return self.terms_accepted.get(user_id, False)

    def accept_terms(self, user_id: str = "default"):
        """
        Mark terms as accepted for user.

        Args:
            user_id: User identifier
        """
        self.terms_accepted[user_id] = True
        self._save_terms_status()
        logger.info(f"User {user_id} accepted OSINT terms")

    def check_query(
        self, query: str, user_id: str = "default", query_type: str | list[str] | tuple[str, ...] = "general_osint"
    ) -> tuple:
        """
        Check if query is compliant.

        Args:
            query: Search query
            user_id: User identifier
            query_type: Type of query (email_search, phone_search, general_osint),
                or several types for one query. Quota is reserved for all
                of them or for none.

        Returns:
            Tuple of (allowed: bool, reason: str)

        Example:
            >>> compliance = OSINTCompliance()
            >>> allowed, reason = compliance.check_query("test@example.com", "user1", "email_search")
            >>> allowed
            True
        """
        # Check terms accepted
        if not self.check_terms_accepted(user_id):
            logger.warning(f"Terms not accepted for user {user_id}")
            return (False, "OSINT terms of use must be accepted first")

        # The host activates OSINT via its existing terms setting. API usage
        # and audit records belong to the authenticated caller.
        user_id = _api_quota_owner.get() or user_id

        # Check blacklist
        if self._is_blacklisted(query):
            logger.warning(f"Blacklisted query from {user_id} (hash={_hash_query(query)[:12]})")
            self._log_violation(user_id, query, "blacklisted_content")
            return (False, "Query contains prohibited content")

        query_types = [query_type] if isinstance(query_type, str) else list(query_type)

        # Check rate limit
        denied = self._reserve_requests(user_id, query_types)
        if denied:
            logger.warning(f"Rate limit exceeded for {user_id} ({denied})")
            self._log_violation(user_id, query, "rate_limit_exceeded")
            return (False, f"Rate limit exceeded for {denied}")

        # Log query
        for qtype in query_types:
            self._log_query(user_id, query, qtype)

        return (True, "Query approved")

    def _is_blacklisted(self, query: str) -> bool:
        """
        Check if query contains blacklisted terms.

        Args:
            query: Search query

        Returns:
            True if blacklisted
        """
        # Whole words plus common inflections ("hacking", "passwords"), so
        # names like "Spyder"/"spyros@..." or "hackathon" are not blocked
        alternatives = "|".join(re.escape(p) for p in self.blacklist_patterns)
        pattern = rf"\b(?:{alternatives})(?:s|es|ed|er|ers|ing|ings)?\b"
        return re.search(pattern, query.lower()) is not None

    def _reserve_request(self, user_id: str, query_type: str) -> bool:
        """Atomically check and consume quota across instances and workers."""
        return self._reserve_requests(user_id, [query_type]) is None

    def _reserve_requests(self, user_id: str, query_types: list[str]) -> str | None:
        """Consume one quota slot per entry, all or none, in one transaction.

        A type listed several times (several addresses in one query) uses as
        many slots.

        Returns the first type whose limit is reached (nothing reserved
        then), or None when every slot was reserved.
        """
        with closing(sqlite3.connect(self.rate_db)) as db, db:
            db.execute("BEGIN IMMEDIATE")
            now = time.time()
            db.execute("DELETE FROM requests WHERE requested_at <= ?", (now - _RATE_WINDOW_SECONDS,))
            for query_type, needed in Counter(query_types).items():
                count, = db.execute(
                    "SELECT COUNT(*) FROM requests WHERE user_id = ? AND query_type = ?",
                    (user_id, query_type),
                ).fetchone()
                if count + needed > self.rate_limits.get(query_type, _DEFAULT_RATE_LIMIT):
                    return query_type
            db.executemany(
                "INSERT INTO requests VALUES (?, ?, ?)",
                [(user_id, query_type, now) for query_type in query_types],
            )
            return None

    def _log_query(self, user_id: str, query: str, query_type: str):
        """
        Log OSINT query for audit.

        Args:
            user_id: User identifier
            query: Search query
            query_type: Type of query
        """
        log_file = self.log_dir / f"osint_queries_{datetime.now().strftime('%Y-%m')}.jsonl"
        self._append_audit_entry(log_file, user_id, query, query_type=query_type, status='approved')

    def _log_violation(self, user_id: str, query: str, violation_type: str):
        """
        Log compliance violation.

        Args:
            user_id: User identifier
            query: Search query
            violation_type: Type of violation
        """
        self._append_audit_entry(
            self.log_dir / "violations.jsonl", user_id, query, violation_type=violation_type
        )

        logger.warning(f"Violation logged: {violation_type} from {user_id}")

    @staticmethod
    def _append_audit_entry(log_file: Path, user_id: str, query: str, **fields: str) -> None:
        """Append one JSON line (timestamp, user, query hash, *fields*) to an audit log."""
        entry = {
            'timestamp': datetime.now().isoformat(),
            'user_id': user_id,
            # SECURITY/GDPR: store a hash, not the raw PII query, at rest.
            'query_hash': _hash_query(query),
            **fields,
        }
        with open(log_file, 'a', encoding='utf-8') as f:
            f.write(json.dumps(entry, ensure_ascii=False) + '\n')

    def _load_terms_status(self) -> dict[str, bool]:
        """Load terms acceptance status."""
        if self.terms_file.exists():
            try:
                with open(self.terms_file, encoding='utf-8') as f:
                    return json.load(f)
            except Exception as e:
                logger.error(f"Failed to load terms status: {e}")
        return {}

    def _save_terms_status(self):
        """Save terms acceptance status."""
        try:
            with open(self.terms_file, 'w', encoding='utf-8') as f:
                json.dump(self.terms_accepted, f, indent=2)
        except Exception as e:
            logger.error(f"Failed to save terms status: {e}")

    def get_usage_stats(self, user_id: str = "default") -> dict:
        """
        Get usage statistics for user.

        Args:
            user_id: User identifier

        Returns:
            Dictionary with usage stats
        """
        one_hour_ago = time.time() - _RATE_WINDOW_SECONDS

        user_id = _api_quota_owner.get() or user_id
        # Count requests by type in last hour
        with closing(sqlite3.connect(self.rate_db)) as db:
            recent_requests = [row[0] for row in db.execute(
                "SELECT query_type FROM requests WHERE user_id = ? AND requested_at > ?",
                (user_id, one_hour_ago),
            )]

        stats = {
            'user_id': user_id,
            'total_requests_last_hour': len(recent_requests),
            'by_type': {},
            'remaining_limits': {}
        }

        # Count by type
        for query_type in _DEFAULT_LIMITS:
            count = recent_requests.count(query_type)
            limit = self.rate_limits.get(query_type, _DEFAULT_RATE_LIMIT)
            stats['by_type'][query_type] = count
            stats['remaining_limits'][query_type] = max(0, limit - count)

        return stats

    def display_terms(self) -> str:
        """
        Get terms of use text.

        Returns:
            Terms of use text
        """
        email_limit, phone_limit, general_limit = (
            self.rate_limits.get(query_type, default) for query_type, default in _DEFAULT_LIMITS.items()
        )

        return f"""
╔══════════════════════════════════════════════════════════════╗
║                    OSINT TERMS OF USE                        ║
╚══════════════════════════════════════════════════════════════╝

By using OSINT features, you agree to:

1. Use OSINT features ONLY for legitimate, legal purposes
2. Respect privacy laws (GDPR, CCPA, local regulations)
3. NO harassment, stalking, or intimidation
4. Comply with rate limits and API terms
5. All actions are logged for audit purposes
6. Violations will result in immediate access suspension

✓ Legitimate Use Cases:
  • Security research and threat intelligence
  • Investigative journalism
  • Compliance and due diligence
  • Academic research
  • Legal investigations with proper authorization

✗ Prohibited Use:
  • Stalking or harassment
  • Identity theft or fraud
  • Unauthorized surveillance
  • Privacy violations
  • Any illegal activities

Rate Limits:
  • Email searches: {email_limit}/hour
  • Phone searches: {phone_limit}/hour
  • General OSINT: {general_limit}/hour

All OSINT queries are logged with timestamps and user IDs for
compliance and audit purposes.

By typing 'accept', you acknowledge that you have read and agree
to these terms.
"""
