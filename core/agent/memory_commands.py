"""Explicit memory commands of the CLI: ``remember type:value``, ``recall``, ``forget type:value``.

They run directly on the memory store: no LLM call, no web search, and the
value never leaves the machine. The CLI calls :func:`run_memory_command` before
any other routing. The API does not use it, because its memory endpoints check
roles that a plain ``/query`` request does not.
"""
import logging
import re

from core import memory
from core.agent.memory_forget import process_forget_command
from core.memory.constants import BY_NAME, BY_PLURAL, BY_SINGULAR, MemoryCategory

logger = logging.getLogger("crawllama")

_REMEMBER_RE = re.compile(rf"remember\s+({'|'.join(BY_SINGULAR)}):(.*)", re.IGNORECASE | re.DOTALL)
_FORGET_RE = re.compile(rf"forget\s+({'|'.join(BY_NAME)}|category|all):(.*)", re.IGNORECASE | re.DOTALL)
# Only the whole input counts: "recall election results" is a web search.
_RECALL_RE = re.compile(rf"recall(?:\s+({'|'.join(BY_NAME)}|all))?(?:\s+search:(.+))?", re.IGNORECASE)

_LABELS = {"ip": "IP address", "phone": "Phone number"}


def _unquote(value: str) -> str:
    value = value.strip()
    if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
        return value[1:-1].strip()
    return value


def _remember(spec: MemoryCategory, value: str) -> str:
    label = _LABELS.get(spec.singular, spec.singular.capitalize())
    if not value:
        return f"⚠️ Nothing to store. Example: remember {spec.singular}:<value>"
    store = memory.get_memory_store()
    try:
        stored = getattr(store, spec.remember)(value)
    except ValueError as error:
        return f"⚠️ {label} not stored: {error}"
    if stored:
        return f"✅ {label} stored: {value}"
    if spec.singular == "note":
        return "⚠️ Note could not be saved."
    return f"ℹ️ {label} was not added: it is already stored or could not be saved."


def _recall(category: str | None, search: str | None) -> str:
    store = memory.get_memory_store()
    name = (category or "all").lower()
    specs = BY_PLURAL if name == "all" else {BY_NAME[name].plural: BY_NAME[name]}
    entries = store.search(search.strip()) if search else store.get_all()

    lines = []
    for plural, spec in specs.items():
        items = entries.get(plural) or []
        if items:
            lines.append(f"\n{'IPs' if plural == 'ips' else plural.capitalize()} ({len(items)}):")
            lines.extend(f"  • {item.get(spec.entry_key, '')}" for item in items)
    if not lines:
        return "💾 No matching entries in memory." if search else "💾 No entries saved."
    return "\n".join(["💾 Stored information:", *lines])


def run_memory_command(query: str) -> str | None:
    """Run *query* if it is an explicit memory command; return the reply, else None."""
    query = query.strip()
    try:
        if match := _REMEMBER_RE.fullmatch(query):
            return _remember(BY_SINGULAR[match.group(1).lower()], _unquote(match.group(2)))
        if match := _RECALL_RE.fullmatch(query):
            return _recall(match.group(1), match.group(2))
        if match := _FORGET_RE.fullmatch(query):
            value = _unquote(match.group(2))
            if not value:
                return "⚠️ Nothing to delete. Example: forget email:<value> or forget category:emails"
            return "\n".join(process_forget_command(match.group(1), value)).strip()
    except Exception as error:
        logger.error("Memory command failed (%s)", type(error).__name__)
        return "⚠️ The memory command failed. See the log for details."
    return None
