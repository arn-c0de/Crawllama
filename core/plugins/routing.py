"""Let an agent consult plugin tools: one short LLM decision, then one call.

Costs nothing when no plugin tool is loaded (no LLM call is made).
"""
import logging
import re
from collections.abc import Callable

from core.plugins.manager import get_plugin_manager
from core.plugins.tools import PluginTool

logger = logging.getLogger("crawllama")

#: built-in tool names a plugin tool can never take
BUILTIN_TOOL_NAMES = ("web_search", "wiki_lookup", "rag_search", "read_page", "none")


def active_plugin_tools() -> list[PluginTool]:
    """Tools of the loaded, enabled plugins; ``[]`` on any error."""
    try:
        return get_plugin_manager().get_plugin_tools(reserved=BUILTIN_TOOL_NAMES)
    except Exception as e:
        logger.error(f"Failed to collect plugin tools: {e}")
        return []


def pick_plugin_tool(reply: str, tools: list[PluginTool]) -> PluginTool | None:
    """Map a one-word LLM reply onto a tool (``None`` for "none"/unknown)."""
    # Same normalization as ToolsFlow: "os-info" names the tool os_info
    first = re.split(r"[^a-z0-9_]+", reply.strip().lower().replace("-", "_").lstrip("\"'`*"), maxsplit=1)[0]
    return next((tool for tool in tools if tool.name == first), None)


def consult_plugin_tools(generate: Callable[..., str], query: str) -> tuple[str, str] | None:
    """Ask the LLM whether a plugin tool helps with ``query`` and run it.

    ``generate`` is an LLM client's ``generate`` method. Returns
    ``(tool_name, output)`` or ``None`` if no tool is loaded, none fits, or the
    tool returned nothing. Never raises.
    """
    tools = active_plugin_tools()
    if not tools:
        return None

    listing = "\n".join(f"- {tool.name}: {tool.description}" for tool in tools)
    prompt = f"""Question: "{query[:1000]}"

Do any of these specialised tools provide information needed to answer it?
- none: none of them is relevant
{listing}

Respond with exactly one word: none, {", ".join(tool.name for tool in tools)}"""
    try:
        reply = generate(
            prompt,
            system_prompt="You are a tool router. Answer with one tool name only.",
            purpose="decision",
            max_tokens=12,
        )
    except Exception as e:
        logger.error(f"Plugin tool decision failed: {e}")
        return None

    tool = pick_plugin_tool(str(reply or ""), tools)
    if tool is None:
        return None
    logger.info(f"Consulting plugin tool: {tool.name} ({tool.plugin})")
    output = tool.run(query)
    return (tool.name, output) if output else None
