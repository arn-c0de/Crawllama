"""Agent package entrypoint."""
from core._exports import lazy_exports

_EXPORTS = {
    "SearchAgent": ".agent",
    "OllamaClient": "core.llm_client",
}
__all__ = list(_EXPORTS)
__getattr__ = lazy_exports(__name__, _EXPORTS)
