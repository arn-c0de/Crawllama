"""Role-Based Access Control (RBAC) Manager.

Provides role management and permission checking for API endpoints.
Supports three role levels: admin, user, and read_only.

Security Features:
- Role-based endpoint access control
- API key to role mapping
- Redis-backed role storage
- Permission inheritance (admin > user > read_only)
- Audit logging for role changes

Example Usage:
    rbac_manager = RBACManager(redis_url="redis://localhost:6379/0")

    # Assign role to API key
    rbac_manager.assign_role(api_key_hash="abc123...", role="user")

    # Check permission
    has_permission = rbac_manager.check_permission(
        api_key_hash="abc123...",
        required_role="user"
    )
"""
from collections import Counter
from enum import Enum
from threading import Lock
from typing import Any

from core.security_storage import MemoryRoleStore, RedisRoleStore, RoleStore
from utils.logger import Logger
from utils.redis_utils import connect_redis
from utils.singleton import lazy_singleton

logger = Logger.get(__name__)


class Role(str, Enum):
    """User role enumeration with permission levels."""
    ADMIN = "admin"          # Full access: all operations
    USER = "user"            # Standard access: queries, memory, session
    READ_ONLY = "read_only"  # Read-only access: queries only

    @classmethod
    def from_string(cls, role_str: str) -> "Role | None":
        """Convert string to Role enum.

        Args:
            role_str: Role name as string

        Returns:
            Role enum or None if invalid
        """
        try:
            return cls(role_str.lower())
        except ValueError:
            return None

    # Roles order by level (admin > user > read_only), never by their names:
    # as plain strings "admin" < "user". A string that names no role is level 0.
    def __ge__(self, other: str) -> bool:
        return _role_level(self) >= _role_level(other)

    def __gt__(self, other: str) -> bool:
        return _role_level(self) > _role_level(other)

    def __le__(self, other: str) -> bool:
        return _role_level(self) <= _role_level(other)

    def __lt__(self, other: str) -> bool:
        return _role_level(self) < _role_level(other)


_ROLE_LEVELS: dict[str, int] = {Role.READ_ONLY: 1, Role.USER: 2, Role.ADMIN: 3}


def _role_level(role: str) -> int:
    return _ROLE_LEVELS.get(role, 0)

# Raised (as SecurityStoreUnavailable) when the Redis role store fails.
_ROLE_STORE_DOWN = "Role storage temporarily unavailable"

# Role keys scanned and read per Redis round trip
_ROLE_BATCH_SIZE = 500

# Default role for unauthenticated/new API keys.
# SECURITY: secure-by-default — an unmapped principal gets the least-privileged
# role (read-only) and must be explicitly elevated to gain write/admin access.
DEFAULT_ROLE = Role.READ_ONLY


class RBACManager:
    """Role-Based Access Control manager."""

    def __init__(
        self,
        redis_url: str | None = None,
        max_connections: int = 50,
        fallback_to_memory: bool = True
    ):
        """Initialize RBAC manager.

        Args:
            redis_url: Redis connection URL (e.g., redis://localhost:6379/0)
            max_connections: Maximum Redis connection pool size
            fallback_to_memory: Allow memory storage when Redis is unavailable at initialization
        """
        self.memory_roles: dict[str, Role] = {}  # {api_key_hash: Role}
        self._memory_lock = Lock()

        # Initialize Redis connection (None -> in-memory fallback)
        self.redis_client = connect_redis(
            "RBAC Manager", redis_url, max_connections, allow_fallback=fallback_to_memory
        )

    @property
    def _redis_store(self) -> RedisRoleStore:
        return RedisRoleStore(self.redis_client, _ROLE_STORE_DOWN, _ROLE_BATCH_SIZE)

    @property
    def _store(self) -> RoleStore:
        # Resolved per call, so a replaced client takes effect at once and a
        # configured Redis store is never bypassed for local state.
        if self.redis_client is not None:
            return self._redis_store
        return MemoryRoleStore(self.memory_roles, self._memory_lock)

    def assign_role(self, api_key_hash: str, role: Role, user_info: str | None = None) -> bool:
        """Assign a role to an API key.

        Args:
            api_key_hash: Hashed API key (user identifier)
            role: Role to assign
            user_info: Optional user information for audit log

        Returns:
            True if successful, False otherwise
        """
        if not isinstance(role, Role):
            logger.error(f"Invalid role type: {type(role)}")
            return False

        self._store.set(api_key_hash, role, user_info)
        logger.info("Role assigned: %s", role.value)
        return True

    def get_role(self, api_key_hash: str) -> Role:
        """Return the assigned role, defaulting to read-only for unknown principals."""
        role_str = self._store.get(api_key_hash)
        return (Role.from_string(role_str) if role_str else None) or DEFAULT_ROLE

    def check_permission(self, api_key_hash: str, required_role: Role) -> bool:
        """Check if a user has permission for the required role.

        Uses role hierarchy: admin >= user >= read_only

        Args:
            api_key_hash: Hashed API key (user identifier)
            required_role: Minimum role required

        Returns:
            True if user has sufficient permissions, False otherwise
        """
        if not isinstance(required_role, Role):
            # An unknown requirement ranks lowest in the comparison, which would let everyone in
            logger.error("Invalid required role type: %s", type(required_role))
            return False
        user_role = self.get_role(api_key_hash)
        has_permission = user_role >= required_role

        if not has_permission:
            logger.warning(
                f"Permission denied: user has role {user_role.value}, "
                f"requires {required_role.value}"
            )

        return has_permission

    def revoke_role(self, api_key_hash: str) -> bool:
        """Revoke (delete) a role assignment.

        Args:
            api_key_hash: Hashed API key (user identifier)

        Returns:
            True if role was revoked, False if no role existed
        """
        revoked = self._store.delete(api_key_hash)
        if revoked:
            logger.info("Role revoked")
        return revoked

    def list_roles(self) -> dict[str, str]:
        """List assignments from the current role store."""
        return self._store.all()

    def get_stats(self) -> dict[str, Any]:
        """Get RBAC manager statistics.

        Returns:
            Dictionary with role counts and configuration
        """
        with self._memory_lock:
            memory_role_count = len(self.memory_roles)
        stats: dict[str, Any] = {
            "backend": "redis" if self.redis_client is not None else "memory",
            "default_role": DEFAULT_ROLE.value,
            "memory_role_count": memory_role_count,
        }

        if self.redis_client is not None:
            try:
                roles = self._redis_store.scan()
                counts = Counter(roles.values())
                stats["redis_role_count"] = len(roles)
                stats["role_distribution"] = {role: counts[role] for role in get_role_hierarchy()}
            except Exception as e:
                logger.error("RBAC Manager: Failed to get Redis stats (%s)", type(e).__name__)
                # Do not leak the raw exception (may contain a stack trace /
                # connection string) into the API response; keep it generic.
                stats["redis_error"] = "Failed to query Redis role statistics"

        return stats


@lazy_singleton
def get_rbac_manager() -> RBACManager:
    """Get the global RBAC manager instance.

    Initializes on first call with default configuration.
    """
    return RBACManager()


def get_role_hierarchy() -> list[str]:
    """Get role hierarchy list (highest to lowest).

    Returns:
        List of role names in descending order of permissions
    """
    return [Role.ADMIN.value, Role.USER.value, Role.READ_ONLY.value]
