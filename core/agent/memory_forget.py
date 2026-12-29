"""The ``forget:`` OSINT operator: delete entries from the memory store.

Forms: ``forget:all``, ``forget:category:<name>`` and ``forget:<type>:<value>``
for a single email, phone, IP or username. German category aliases are
accepted on purpose (queries may be German).
"""
import logging

from core.memory_store import get_memory_store

logger = logging.getLogger("crawllama")

# Accepted spellings -> store category
_CATEGORY_ALIASES = {
    **dict.fromkeys(['email', 'emails', 'e-mail', 'e-mails'], 'emails'),
    **dict.fromkeys(['phone', 'phones', 'telefon', 'telefonnummern'], 'phones'),
    **dict.fromkeys(['ip', 'ips'], 'ips'),
    **dict.fromkeys(['username', 'usernames', 'benutzername', 'benutzernamen'], 'usernames'),
    **dict.fromkeys(['domain', 'domains'], 'domains'),
    **dict.fromkeys(['note', 'notes', 'notizen'], 'notes'),
}

# Store category -> human-readable plural
_CATEGORY_LABELS = {
    'emails': 'emails',
    'phones': 'phone numbers',
    'ips': 'IP addresses',
    'usernames': 'usernames',
    'domains': 'domains',
    'notes': 'notes',
}

# Single-item type -> (memory store method, label)
_ITEM_FORGETTERS = {
    **dict.fromkeys(['email', 'emails'], ('forget_email', 'email')),
    **dict.fromkeys(['phone', 'phones'], ('forget_phone', 'phone number')),
    **dict.fromkeys(['ip', 'ips'], ('forget_ip', 'IP address')),
    **dict.fromkeys(['username', 'usernames'], ('forget_username', 'username')),
}


def _forget_category(memory, forget_value: str) -> list[str]:
    category = _CATEGORY_ALIASES.get(forget_value.lower())
    if category is None:
        return [
            f"⚠️ **Unknown category:** {forget_value}",
            "Available categories: emails, phones, ips, usernames, domains, notes",
        ]
    if memory.clear_category(category):
        logger.info(f"Cleared category {category} via forget:category")
        return [f"✅ **All {_CATEGORY_LABELS.get(category, category)} deleted from memory.**"]
    return [f"⚠️ **Could not delete category:** {category}"]


def _forget_item(memory, forget_type: str, forget_value: str) -> list[str]:
    forgetter = _ITEM_FORGETTERS.get(forget_type.lower())
    if forgetter is None:
        return [
            f"⚠️ **Unknown type:** {forget_type}",
            "Available types: email, phone, ip, username, category, all",
        ]
    method_name, item_type = forgetter
    if getattr(memory, method_name)(forget_value):
        logger.info(f"Forgot {forget_type} entry from memory")
        return [f"✅ **{item_type} deleted:** {forget_value}"]
    logger.info(f"Failed to forget {forget_type} entry - not found in memory")
    return [f"⚠️ **{item_type} not found:** {forget_value}"]


def process_forget_command(forget_type: str, forget_value: str) -> list[str]:
    """Run a ``forget:`` command and return the report lines."""
    memory = get_memory_store()
    response_parts = ["\n═══ Memory Store Forget ═══\n"]

    try:
        kind = forget_type.lower()
        if kind == 'all':
            if memory.clear_all():
                logger.info("Cleared all memory entries via forget:all command")
                response_parts.append("✅ **All entries deleted from memory.**")
            else:
                response_parts.append("⚠️ **Could not clear memory.**")
        elif kind == 'category':
            response_parts.extend(_forget_category(memory, forget_value))
        else:
            response_parts.extend(_forget_item(memory, forget_type, forget_value))
    except Exception as e:
        logger.error(f"Error processing forget command: {type(e).__name__}", exc_info=True)
        # no raw exception text in the answer (returned over the API)
        response_parts.append("⚠️ **Error deleting:** the entry could not be removed. See the log for details.")

    return response_parts
