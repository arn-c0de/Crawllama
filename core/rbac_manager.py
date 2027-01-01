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

from utils.datetime_utils import utcnow
from utils.logger import Logger
from utils.redis_utils import connect_redis, security_store_errors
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

    def __ge__(self, other: 'Role') -> bool:
        """Compare role levels (admin > user > read_only)."""
        return _ROLE_LEVELS.get(self, 0) >= _ROLE_LEVELS.get(other, 0)


_ROLE_LEVELS = {Role.READ_ONLY: 1, Role.USER: 2, Role.ADMIN: 3}

# HTTP methods that change state and therefore need at least the USER role.
_STATE_CHANGING_METHODS = frozenset({"POST", "PUT", "PATCH", "DELETE"})

# Raised (as SecurityStoreUnavailable) when the Redis role store fails.
_ROLE_STORE_DOWN = "Role storage temporarily unavailable"

# Role keys scanned and read per Redis round trip
_ROLE_BATCH_SIZE = 500

# Default role for unauthenticated/new API keys.
# SECURITY: secure-by-default — an unmapped principal gets the least-privileged
# role (read-only) and must be explicitly elevated to gain write/admin access.
DEFAULT_ROLE = Role.READ_ONLY


# Role-permission mapping for endpoints
ENDPOINT_PERMISSIONS = {
    # Admin-only endpoints
    "/config": Role.ADMIN,
    "/cache/clear": Role.ADMIN,
    "/plugins": Role.ADMIN,
    "/admin": Role.ADMIN,

    # User endpoints (write operations)
    "/memory/remember": Role.USER,
    "/memory/forget": Role.USER,
    "/session/clear": Role.USER,
    "/session/save": Role.USER,
    "/session/load": Role.USER,

    # Read-only endpoints (all roles)
    "/query": Role.READ_ONLY,
    "/query-adaptive": Role.READ_ONLY,
    "/osint/query": Role.READ_ONLY,
    "/memory/recall": Role.READ_ONLY,
    "/memory/stats": Role.READ_ONLY,
    "/stats": Role.READ_ONLY,
    "/health": Role.READ_ONLY,
    "/api": Role.READ_ONLY,
}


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
        self.using_redis = self.redis_client is not None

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

        if self.redis_client is not None:
            with security_store_errors(_ROLE_STORE_DOWN), self.redis_client.pipeline() as transaction:
                transaction.set(f"rbac:role:{api_key_hash}", role.value)
                transaction.hset(f"rbac:meta:{api_key_hash}", mapping={
                    "role": role.value,
                    "assigned_at": utcnow().isoformat(),
                    "user_info": user_info or "unknown",
                })
                transaction.execute()
            logger.info("Role assigned: %s", role.value)
        else:
            with self._memory_lock:
                self.memory_roles[api_key_hash] = role
            logger.info("Role assigned (memory): %s", role.value)
        return True

    def get_role(self, api_key_hash: str) -> Role:
        """Return the assigned role, defaulting to read-only for unknown principals."""
        if self.redis_client is None:
            with self._memory_lock:
                return self.memory_roles.get(api_key_hash, DEFAULT_ROLE)

        with security_store_errors(_ROLE_STORE_DOWN):
            role_str = self.redis_client.get(f"rbac:role:{api_key_hash}")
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
        if self.redis_client is not None:
            with security_store_errors(_ROLE_STORE_DOWN):
                revoked = self.redis_client.delete(f"rbac:role:{api_key_hash}", f"rbac:meta:{api_key_hash}") > 0
        else:
            with self._memory_lock:
                revoked = self.memory_roles.pop(api_key_hash, None) is not None

        if revoked:
            logger.info("Role revoked")
        return revoked

    def list_roles(self) -> dict[str, str]:
        """List assignments from the current role store."""
        if self.redis_client is None:
            with self._memory_lock:
                roles = self.memory_roles.copy()
            return {principal: role.value for principal, role in roles.items()}

        with security_store_errors(_ROLE_STORE_DOWN):
            return self._redis_roles()

    def _redis_roles(self) -> dict[str, str]:
        """Read all role assignments, fetching the values in batches."""
        prefix = "rbac:role:"
        # SCAN may return a key more than once
        keys = list(dict.fromkeys(self.redis_client.scan_iter(f"{prefix}*", count=_ROLE_BATCH_SIZE)))
        roles = {}
        for start in range(0, len(keys), _ROLE_BATCH_SIZE):
            batch = keys[start:start + _ROLE_BATCH_SIZE]
            for key, role in zip(batch, self.redis_client.mget(batch), strict=True):
                if role is not None:  # revoked since the scan
                    roles[key.removeprefix(prefix)] = role
        return roles

    def get_endpoint_required_role(self, endpoint: str, method: str) -> Role | None:
        """Get the required role for an endpoint.

        Args:
            endpoint: API endpoint path
            method: HTTP method (GET, POST, etc.)

        Returns:
            Required role or None if no restriction
        """
        # Exact match
        if endpoint in ENDPOINT_PERMISSIONS:
            return ENDPOINT_PERMISSIONS[endpoint]

        # Prefix match for dynamic endpoints
        for pattern, role in ENDPOINT_PERMISSIONS.items():
            if endpoint.startswith(pattern):
                return role

        # Default: require USER role for state-changing methods
        if method in _STATE_CHANGING_METHODS:
            return Role.USER

        # GET/HEAD/OPTIONS: allow all roles
        return Role.READ_ONLY

    def get_stats(self) -> dict[str, Any]:
        """Get RBAC manager statistics.

        Returns:
            Dictionary with role counts and configuration
        """
        with self._memory_lock:
            memory_role_count = len(self.memory_roles)
        stats = {
            "backend": "redis" if self.using_redis else "memory",
            "default_role": DEFAULT_ROLE.value,
            "memory_role_count": memory_role_count,
        }

        if self.redis_client and self.using_redis:
            try:
                roles = self._redis_roles()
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
