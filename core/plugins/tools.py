"""Expose plugin tool callables to the agent under stable, unique names."""
import inspect
import logging
import re
from collections.abc import Callable, Iterable
from dataclasses import dataclass

logger = logging.getLogger("crawllama")

MAX_TOOL_OUTPUT_CHARS = 8000


@dataclass(frozen=True)
class PluginTool:
    """A plugin-provided tool the agent can route a query to."""

    name: str
    description: str
    func: Callable[[str], object]
    plugin: str

    def run(self, query: str) -> str:
        """Call the tool with the query; never raises, output is capped."""
        try:
            result = self.func(query)
            text = "" if result is None else str(result)
        except Exception as e:
            logger.error(f"Plugin tool '{self.name}' ({self.plugin}) failed: {e}")
            return ""
        return text[:MAX_TOOL_OUTPUT_CHARS]


def tool_name(func: Callable) -> str:
    """Router-safe name (``[a-z0-9_]``) for a tool callable."""
    raw = getattr(func, "name", None) or getattr(func, "__name__", "") or "tool"
    name = re.sub(r"[^a-z0-9_]+", "_", str(raw).lower()).strip("_")
    return name or "tool"


def tool_description(func: Callable) -> str:
    """First line of the tool's description or docstring."""
    text = getattr(func, "description", None) or inspect.getdoc(func) or ""
    first = str(text).strip().splitlines()[0] if str(text).strip() else ""
    return first[:200] or "plugin tool"


def build_plugin_tools(
    contributions: Iterable[tuple[str, Callable]],
    reserved: Iterable[str] = (),
) -> list[PluginTool]:
    """Turn ``(plugin_name, callable)`` pairs into uniquely named tools.

    A name that collides with a built-in tool (``reserved``) or an earlier
    plugin tool is skipped with a warning, so a plugin can never shadow
    ``web_search`` & co.
    """
    taken = {name.lower() for name in reserved} | {"none"}
    tools: list[PluginTool] = []
    for plugin_name, func in contributions:
        if not callable(func):
            logger.warning(f"Plugin '{plugin_name}' returned a non-callable tool; ignored")
            continue
        name = tool_name(func)
        if name in taken:
            logger.warning(f"Plugin tool '{name}' of '{plugin_name}' ignored: name already in use")
            continue
        taken.add(name)
        tools.append(PluginTool(name, tool_description(func), func, plugin_name))
    return tools
