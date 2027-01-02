"""
Quota management mixin for the memory store.
Enforces per-user and global entry limits.
"""

from collections import Counter

from utils.logger import Logger

from ._host import StoreHost
from .constants import CATEGORIES, DEFAULT_USER_ID

logger = Logger.get(__name__)


class QuotaMixin(StoreHost):
    """Mixin providing quota checks for memory categories."""

    def _check_user_limit(self, category: str, user_id: str) -> bool:
        """
        Check if user has reached their quota for a category.

        Args:
            category: Memory category (emails, phones, etc.)
            user_id: User identifier

        Returns:
            True if user is within limits, False if quota exceeded
        """
        used = self._count_user_entries(category, user_id)

        if used >= self.per_user_limit:
            logger.warning(
                f"User {user_id} reached per-user limit for {category}: "
                f"{used}/{self.per_user_limit}"
            )
            return False

        return True

    def _count_user_entries(self, category: str, user_id: str) -> int:
        """Number of entries *user_id* owns in *category*."""
        return sum(1 for entry in self.data.get(category, []) if entry.get('user_id', DEFAULT_USER_ID) == user_id)

    def _validate_import_quotas(self, candidate: dict) -> None:
        """Check the final counts after merging duplicates, including legacy rows."""
        for category in CATEGORIES:
            entries = candidate[category]
            if len(entries) > self.global_limit:
                raise ValueError(f"Global quota exceeded for {category}")
            owners = Counter(entry.get("user_id", DEFAULT_USER_ID) for entry in entries)
            if any(count > self.per_user_limit for count in owners.values()):
                raise ValueError(f"Per-user quota exceeded for {category}")

    def _enforce_quotas(self, category: str, user_id: str) -> None:
        """Raise ``ValueError`` if *user_id* or the store is full for *category*."""
        if not self._check_user_limit(category, user_id):
            raise ValueError(
                f"Per-user quota exceeded for {category}. "
                f"Limit: {self.per_user_limit} entries per user."
            )
        if not self._check_global_limit(category):
            raise ValueError(
                f"Global quota exceeded for {category}. "
                f"Limit: {self.global_limit} total entries."
            )

    def _check_global_limit(self, category: str) -> bool:
        """
        Check if global quota for a category is reached.

        Args:
            category: Memory category

        Returns:
            True if within limits, False if quota exceeded
        """
        total_entries = len(self.data.get(category, []))

        if total_entries >= self.global_limit:
            logger.warning(
                f"Global limit reached for {category}: "
                f"{total_entries}/{self.global_limit}"
            )
            return False

        return True

    def get_user_quota_status(self, user_id: str) -> dict[str, dict[str, int]]:
        """
        Get quota status for a specific user.

        Args:
            user_id: User identifier

        Returns:
            Dictionary with usage and limits per category
        """
        status = {}
        for category in CATEGORIES:
            used = self._count_user_entries(category, user_id)
            status[category] = {
                'used': used,
                'limit': self.per_user_limit,
                'remaining': max(0, self.per_user_limit - used),
                'percentage': int(used * 100 / self.per_user_limit) if self.per_user_limit > 0 else 100
            }

        return status
