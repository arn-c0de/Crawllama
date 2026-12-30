"""
Modular memory store package for OSINT intelligence data.

Survives session clear and provides long-term storage for important findings.

Security Features:
- Per-user entry limits to prevent DoS attacks
- Global entry limits as fallback
- User ID tracking for all entries
"""
from core._exports import lazy_exports

__version__ = "2.0.0"
_EXPORTS = {
    "MemoryStore": ".store",
    "get_memory_store": ".store",
    "DEFAULT_PER_USER_LIMIT": ".constants",
    "DEFAULT_GLOBAL_LIMIT": ".constants",
    "DEFAULT_USER_ID": ".constants",
    "CATEGORIES": ".constants",
}
__all__ = list(_EXPORTS)
__getattr__ = lazy_exports(__name__, _EXPORTS)
