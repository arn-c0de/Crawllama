"""Memory command handlers for OSINTTool (remember / recall / forget).

The tool accepts singular item types and plural recall categories.
"""
import logging
from collections.abc import Callable
from typing import TYPE_CHECKING, Protocol

from core.memory.constants import BY_NAME, BY_PLURAL, BY_SINGULAR

if TYPE_CHECKING:
    from core.memory.store import MemoryStore

    class _MemoryHost(Protocol):
        """What the mixin expects from its host; ``object`` at runtime."""

        @property
        def memory(self) -> MemoryStore: ...
else:
    _MemoryHost = object

logger = logging.getLogger("crawllama")


def _item_label(name: str) -> str:
    return "IP" if name == "ip" else name.capitalize()


def _run_typed_memory_op(
    operation: str,
    type_: str,
    value,
    run: Callable[[], tuple[bool, str] | None],
) -> dict:
    """Run a remember/forget command and build its result dict.

    *run* returns ``(success, message)``, or None for an unknown type. An
    exception becomes an ``Error: ...`` message and is logged.
    """
    result = {
        'operation': operation,
        'type': type_,
        'value': value,
        'success': False
    }
    try:
        outcome = run()
        if outcome is None:
            result['message'] = f"Unknown {operation} type: {type_}"
        else:
            result['success'], result['message'] = outcome
    except Exception as e:
        result['message'] = f"Error: {e}"
        logger.error(f"{operation.capitalize()} operation failed: {e}")
    return result


class OSINTMemoryOpsMixin(_MemoryHost):
    """remember / recall / forget handlers; the host class provides ``self.memory``."""

    def _handle_remember(self, parsed) -> dict:
        """Handle remember operation (dispatch by remember_type)."""
        remember_type = parsed.remember_type.lower()
        value = parsed.remember_value

        def run() -> tuple[bool, str] | None:
            spec = BY_SINGULAR.get(remember_type)
            if spec is None:
                return None
            success = getattr(self.memory, spec.remember)(value)
            if remember_type == 'note':
                return success, "Note added successfully" if success else "Could not save note"
            label = _item_label(remember_type)
            return success, (
                f"{label} {value} remembered" if success
                else f"{label} {value} already in memory"
            )

        return _run_typed_memory_op('remember', remember_type, value, run)

    def _handle_recall(self, parsed) -> dict:
        """Handle recall operation (search, full dump, or single category)."""
        category = parsed.recall_category.lower() if parsed.recall_category else 'all'
        query = parsed.recall_query

        result = {
            'operation': 'recall',
            'category': category,
            'query': query,
            'data': {}
        }

        try:
            if query:
                # Search across all categories
                result['data'] = self.memory.search(query)
                result['message'] = f"Search results for '{query}'"
            elif category == 'all':
                # Summary first, then every category
                result['data'] = {
                    'summary': self.memory.get_summary(),
                    **{name: getattr(self.memory, spec.recall)() for name, spec in BY_PLURAL.items()},
                }
                result['message'] = "All stored data retrieved"
            elif category in BY_PLURAL:
                label = "IPs" if category == "ips" else category
                items = getattr(self.memory, BY_PLURAL[category].recall)()
                result['data'][category] = items
                result['message'] = f"Retrieved {len(items)} {label}"
            else:
                result['message'] = f"Unknown category: {category}"

        except Exception as e:
            result['message'] = f"Error: {e}"
            result['error'] = str(e)
            logger.error(f"Recall operation failed: {e}")

        return result

    def _handle_forget(self, parsed) -> dict:
        """Handle forget operation (dispatch by forget_type)."""
        forget_type = parsed.forget_type.lower()
        value = parsed.forget_value

        def run() -> tuple[bool, str] | None:
            if forget_type == 'all':
                cleared = self.memory.clear_all()
                return cleared, "All memory cleared" if cleared else "Could not clear memory"
            if forget_type == 'category':
                success = value in BY_NAME and self.memory.clear_category(value)
                return success, f"Category {value} cleared" if success else f"Category {value} not found"
            spec = BY_SINGULAR.get(forget_type)
            if spec is None:
                return None
            success = getattr(self.memory, spec.forget)(value)
            label = "Note" if forget_type == "note" else f"{_item_label(forget_type)} {value}"
            return success, f"{label} forgotten" if success else f"{label} not found in memory"

        return _run_typed_memory_op('forget', forget_type, value, run)
