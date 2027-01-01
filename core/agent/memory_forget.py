"""Dispatch memory deletions with agent-specific permissions and category aliases."""
import logging
import re

from core import memory
from core.memory.constants import BY_NAME, CATEGORIES
from core.memory.persistence import MEMORY_WRITE_DENIED, memory_writes_allowed

logger = logging.getLogger("crawllama")

# Only category commands accept these additional spellings.
_CATEGORY_ALIASES = {
    "e-mail": "email", "e-mails": "email",
    "telefon": "phone", "telefonnummern": "phone",
    "benutzername": "username", "benutzernamen": "username",
    "notizen": "note",
}
_CATEGORY_LABELS = {"phones": "phone numbers", "ips": "IP addresses"}

# Keep agent-initiated single deletions limited to the four supported item types.
_ITEM_LABELS = {"email": "email", "phone": "phone number", "ip": "IP address", "username": "username"}


def _unsupported_item_message(kind: str) -> str:
    return f"Individual {kind} deletion is available through the memory tool or API."


def unsupported_forget_notice(query: str) -> str | None:
    """Keep unsupported commands and their potentially private values out of search and LLM calls."""
    match = re.match(r"^\s*forget\s+(\w+):", query, re.IGNORECASE)
    if match:
        spec = BY_NAME.get(match.group(1).lower())
        if spec and spec.singular not in _ITEM_LABELS:
            return _unsupported_item_message(spec.singular)
    return None


def _forget_category(forget_value: str) -> list[str]:
    name = forget_value.lower()
    spec = BY_NAME.get(_CATEGORY_ALIASES.get(name, name))
    if spec is None:
        return [
            f"⚠️ **Unknown category:** {forget_value}",
            "Available categories: " + ", ".join(CATEGORIES),
        ]
    category = spec.plural
    if memory.get_memory_store().clear_category(category):
        logger.info(f"Cleared category {category} via forget:category")
        return [f"✅ **All {_CATEGORY_LABELS.get(category, category)} deleted from memory.**"]
    return [f"⚠️ **Could not delete category:** {category}"]


def _forget_item(forget_type: str, forget_value: str) -> list[str]:
    spec = BY_NAME.get(forget_type.lower())
    if spec is None:
        return [
            f"⚠️ **Unknown type:** {forget_type}",
            "Available types: " + ", ".join((*_ITEM_LABELS, "category", "all")),
        ]
    item_type = _ITEM_LABELS.get(spec.singular)
    if item_type is None:
        return [_unsupported_item_message(spec.singular)]
    if getattr(memory.get_memory_store(), spec.forget)(forget_value):
        logger.info(f"Forgot {forget_type} entry from memory")
        return [f"✅ **{item_type} deleted:** {forget_value}"]
    logger.info(f"Failed to forget {forget_type} entry - not found in memory")
    return [f"⚠️ **{item_type} not found:** {forget_value}"]


def process_forget_command(forget_type: str, forget_value: str) -> list[str]:
    """Run a ``forget:`` command and return the report lines."""
    if not memory_writes_allowed():
        return [MEMORY_WRITE_DENIED]

    response_parts = ["\n═══ Memory Store Forget ═══\n"]

    try:
        kind = forget_type.lower()
        if kind == 'all':
            if memory.get_memory_store().clear_all():
                logger.info("Cleared all memory entries via forget:all command")
                response_parts.append("✅ **All entries deleted from memory.**")
            else:
                response_parts.append("⚠️ **Could not clear memory.**")
        elif kind == 'category':
            response_parts.extend(_forget_category(forget_value))
        else:
            response_parts.extend(_forget_item(forget_type, forget_value))
    except Exception as e:
        logger.error(f"Error processing forget command: {type(e).__name__}", exc_info=True)
        # no raw exception text in the answer (returned over the API)
        response_parts.append("⚠️ **Error deleting:** the entry could not be removed. See the log for details.")

    return response_parts
