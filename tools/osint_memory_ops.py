"""Memory command handlers for OSINTTool (remember / recall / forget).

OSINTTool inherits them from OSINTMemoryOpsMixin; each handler dispatches via
the tables below on ``self.memory``.
"""
import logging
from collections.abc import Callable

logger = logging.getLogger("crawllama")


# Data-driven dispatch tables for the memory commands. Each maps a command
# keyword to the memory-store method (resolved via getattr) plus its labels,
# replacing what used to be three long if/elif ladders.
_REMEMBER_DISPATCH = {
    'email':    ('remember_email',    'Email'),
    'phone':    ('remember_phone',    'Phone'),
    'ip':       ('remember_ip',       'IP'),
    'username': ('remember_username', 'Username'),
    'domain':   ('remember_domain',   'Domain'),
}

_RECALL_GETTERS = {
    'emails':    ('get_all_emails',    'emails'),
    'phones':    ('get_all_phones',    'phones'),
    'ips':       ('get_all_ips',       'IPs'),
    'usernames': ('get_all_usernames', 'usernames'),
    'domains':   ('get_all_domains',   'domains'),
    'notes':     ('get_all_notes',     'notes'),
}

_FORGET_DISPATCH = {
    'email':    ('forget_email',    'Email {v} forgotten',    'Email {v} not found in memory'),
    'phone':    ('forget_phone',    'Phone {v} forgotten',    'Phone {v} not found in memory'),
    'ip':       ('forget_ip',       'IP {v} forgotten',       'IP {v} not found in memory'),
    'username': ('forget_username', 'Username {v} forgotten', 'Username {v} not found in memory'),
    'domain':   ('forget_domain',   'Domain {v} forgotten',   'Domain {v} not found in memory'),
    'note':     ('forget_note',     'Note forgotten',         'Note not found in memory'),
    'category': ('clear_category',  'Category {v} cleared',   'Category {v} not found'),
}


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


class OSINTMemoryOpsMixin:
    """remember / recall / forget handlers; the host class provides ``self.memory``."""

    def _handle_remember(self, parsed) -> dict:
        """Handle remember operation (dispatch by remember_type)."""
        remember_type = parsed.remember_type.lower()
        value = parsed.remember_value

        def run() -> tuple[bool, str] | None:
            if remember_type == 'note':
                saved = self.memory.add_note(value)
                return saved, "Note added successfully" if saved else "Could not save note"
            if remember_type not in _REMEMBER_DISPATCH:
                return None
            method_name, label = _REMEMBER_DISPATCH[remember_type]
            success = getattr(self.memory, method_name)(value)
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
                    **{name: getattr(self.memory, getter)() for name, (getter, _label) in _RECALL_GETTERS.items()},
                }
                result['message'] = "All stored data retrieved"
            elif category in _RECALL_GETTERS:
                getter, label = _RECALL_GETTERS[category]
                items = getattr(self.memory, getter)()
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
            if forget_type not in _FORGET_DISPATCH:
                return None
            method_name, ok_msg, fail_msg = _FORGET_DISPATCH[forget_type]
            success = getattr(self.memory, method_name)(value)
            return success, (ok_msg if success else fail_msg).format(v=value)

        return _run_typed_memory_op('forget', forget_type, value, run)
