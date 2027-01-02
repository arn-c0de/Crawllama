"""Interactive-mode command handlers (/help, /clear, /settings, /export, ...)."""
import difflib
import json
import logging
import re
from copy import deepcopy

from rich.markup import escape
from rich.panel import Panel

from _version import __version__ as VERSION
from cli.config import active_config_path, save_config
from cli.context_display import show_context_status  # noqa: F401 - dispatched by name via _AGENT_COMMANDS
from cli.ollama import (
    SMALL_CONTEXT_WINDOW,
    context_limits,
    fetch_local_ollama_models,
    is_installed,
    with_default_tag,
)
from cli.plugin_commands import run_plugin_command, show_plugins
from cli.providers import configured_provider, valid_model_name
from cli.settings_editor import edit_settings, show_settings
from cli.ui import confirm, console
from core.agent import SearchAgent
from utils.private_files import RevisionConflict

logger = logging.getLogger(__name__)


#: built-in slash commands (without the slash); used for completion and hints
COMMAND_DESCRIPTIONS = {
    "help": "Show this help",
    "hilfe": "Show this help (German)",
    "clear": "Reset session (history + cache)",
    "clear-cache": "Clear cache only",
    "clear-memory": "Clear memory store only",
    "memory-clear": "Clear memory store only",
    "clear-all": "Clear session, cache and memory",
    "save": "Save session",
    "load": "Reload session",
    "export": "Export memory as file",
    "export-memory": "Export memory as file",
    "export-report": "Export last report (md|txt)",
    "stats": "Show agent statistics",
    "status": "Show context usage",
    "model": "Show installed models / switch model",
    "settings": "View/change settings",
    "restart": "Restart agent (reload config)",
    "plugins": "Show loaded plugins and commands",
    "exit": "Exit",
    "quit": "Exit",
}

_COMMAND_LIKE = re.compile(r"^[A-Za-z][\w-]*$")


def get_command_descriptions() -> dict[str, str]:
    """Slash command name (no slash) -> description, plugins included."""
    commands = dict(COMMAND_DESCRIPTIONS)
    try:
        from core.plugins import get_plugin_manager
        for name in get_plugin_manager().get_all_commands():
            commands.setdefault(name, "Plugin command")
    except Exception as exc:  # completion must never break input
        logger.debug(f"Plugin commands unavailable for completion: {exc}")
    return commands


def get_command_names() -> list[str]:
    """Slash command names (no slash) for tab completion, plugins included."""
    return sorted(get_command_descriptions())


def _print_command_list() -> None:
    """Compact list of all slash commands (for a bare ``/``)."""
    descriptions = get_command_descriptions()
    width = max(len(n) for n in descriptions) + 1
    lines = "\n".join(f"  [cyan]/{n:<{width}}[/cyan] {d}" for n, d in sorted(descriptions.items()))
    console.print(f"[bold cyan]Commands[/bold cyan] [dim](details: /help)[/dim]\n{lines}")


def _print_command_help(name: str) -> None:
    """Help for a single command: ``/help model``."""
    name = name.lstrip("/").lower()
    description = get_command_descriptions().get(name)
    if description is None:
        console.print(f"[yellow]No command /{name}. Type /help for all commands.[/yellow]")
    else:
        console.print(f"[cyan]/{name}[/cyan] - {description}")


def _report_unknown_command(query: str) -> bool:
    """Hint for an unknown ``/word``; returns True if the input was command-like.

    Only a single bare word counts (``/hlep``); longer text such as
    ``/what is python`` is still treated as a normal query.
    """
    word = query.strip()
    if not _COMMAND_LIKE.match(word):
        return False
    close = difflib.get_close_matches(word.lower(), get_command_names(), n=1)
    hint = f" Did you mean [bold]/{close[0]}[/bold]?" if close else ""
    console.print(f"[yellow]Unknown command /{word}.{hint} Type /help for all commands.[/yellow]")
    return True


def _print_interactive_banner(*, enable_web: bool = True) -> None:
    """Show the interactive mode welcome banner with the current version."""
    if not enable_web:
        console.print(Panel.fit(
            f"[bold cyan]CrawlLama v{VERSION}[/bold cyan]\n"
            "Web search and multi-hop routing disabled.\n"
            "Type [yellow]/help[/yellow] for commands or [yellow]/exit[/yellow] to quit.",
            border_style="cyan",
        ))
        return
    console.print(Panel.fit(
        f"[bold cyan]CrawlLama v{VERSION} - AI Search Agent with Adaptive Intelligence[/bold cyan]\n"
        "Intelligent agent selection based on query complexity.\n\n"
        f"[dim]Version: {VERSION} | [green]Adaptive Mode: ALWAYS ON[/green][/dim]\n\n"
        "[bold yellow][AI] How it works:[/bold yellow]\n"
        "  • [green]LOW[/green] complexity  → SearchAgent (fast, direct)\n"
        "  • [yellow]MID[/yellow] complexity  → SearchAgent (web search)\n"
        "  • [red]HIGH[/red] complexity → MultiHop (up to 5 hops, deep analysis)\n"
        "  • Automatic escalation on low confidence\n"
        "  • Resource-aware degradation\n\n"
        "Commands [dim](slash-prefixed)[/dim]:\n"
        "  [yellow]/help[/yellow]        - Show complete help\n"
        "  [yellow]/clear[/yellow]       - Reset session (history + cache)\n"
        "  [yellow]/stats[/yellow]       - Show statistics\n"
        "  [yellow]/status[/yellow]      - Show context usage\n"
        "  [yellow]/model[/yellow]       - Show/switch model\n"
        "  [yellow]/settings[/yellow]    - View/change settings\n"
        "  [yellow]/export[/yellow]      - Export memory\n"
        "  [yellow]/exit, /quit[/yellow] - Exit\n\n"
        "[dim]Tip: Every query is automatically analyzed for optimal agent selection![/dim]",
        border_style="cyan"
    ))


def _print_help() -> None:
    """Show the help menu with all commands."""
    console.print(Panel.fit(
        "[bold cyan]CrawlLama - Help & Commands[/bold cyan]\n\n"
        "[bold yellow]🔧 System Commands [dim](slash-prefixed)[/dim]:[/bold yellow]\n"
        "  [cyan]/help, /hilfe, /?[/cyan]  - Show this help\n"
        "  [cyan]/clear[/cyan]             - Reset session (history + cache)\n"
        "  [cyan]/clear-cache[/cyan]       - Clear cache only\n"
        "  [cyan]/clear-memory[/cyan]      - Clear memory store only (alias: /memory-clear)\n"
        "  [cyan]/clear-all[/cyan]         - Clear everything (session + cache + memory)\n"
        "  [cyan]/save[/cyan]              - Save session manually\n"
        "  [cyan]/load[/cyan]              - Reload session\n"
        "  [cyan]/export, /export-memory, /speichere ab[/cyan] - Export memory as file\n"
        "  [cyan]/export-report md[/cyan]  - Export last report as Markdown\n"
        "  [cyan]/export-report txt[/cyan] - Export last report as plain text\n"
        "  [cyan]/stats[/cyan]             - Show agent statistics\n"
        "  [cyan]/status[/cyan]            - Show context usage\n"
        "  [cyan]/model [name][/cyan]      - Show installed models / switch model\n"
        "  [cyan]/settings[/cyan]          - View/change settings\n"
        "  [cyan]/restart[/cyan]           - Restart agent (reload config)\n"
        "  [cyan]/plugins[/cyan]           - Show loaded plugins and their commands\n"
        "  [cyan]/exit, /quit[/cyan]        - Exit program\n\n"
        "[bold yellow][AI] Adaptive Intelligence (when web search is enabled):[/bold yellow]\n"
        "  [dim]Automatically selects best agent based on query complexity:[/dim]\n"
        "  [dim]• [green]LOW[/green] complexity  → SearchAgent (fast, direct answers)[/dim]\n"
        "  [dim]• [yellow]MID[/yellow] complexity  → SearchAgent (web search)[/dim]\n"
        "  [dim]• [red]HIGH[/red] complexity → MultiHopAgent (up to 5 hops, deep analysis)[/dim]\n"
        "  [dim]Features: Confidence-based escalation, resource monitoring, automatic fallback[/dim]\n\n"
        "[bold yellow]💾 Memory Store:[/bold yellow]\n"
        "  [cyan]remember email:...[/cyan] - Store email\n"
        "  [cyan]remember phone:...[/cyan] - Store phone number\n"
        "  [cyan]remember ip:...[/cyan]    - Store IP address\n"
        "  [cyan]remember note:...[/cyan]  - Store note\n"
        "  [cyan]recall[/cyan]             - Show all stored data\n"
        "  [cyan]recall emails[/cyan]      - Show emails only\n"
        "  [cyan]forget email:...[/cyan]   - Delete specific email\n"
        "  [cyan]forget category:emails[/cyan] - Delete all emails\n"
        "  [cyan]/clear-memory[/cyan]      - Clear entire memory store\n"
        "  [cyan]/export[/cyan]            - Export memory to file (JSON + TXT)\n\n"
        "[bold yellow][Search] OSINT Operators:[/bold yellow]\n"
        "  [cyan]email:test@example.com[/cyan]  - Email Intelligence\n"
        "  [cyan]phone:+491234567890[/cyan]     - Phone Intelligence\n"
        "  [cyan]ip:8.8.8.8[/cyan]              - IP Intelligence\n"
        "  [cyan]domain:example.com[/cyan]      - Domain Intelligence\n"
        "  [cyan]username:johndoe[/cyan]        - Social Media Check\n"
        "  [cyan]company-history:\"Example Corp\" from:2015 to:2026[/cyan] - Changes of a company website\n"
        "  [cyan]archive-coverage:example.com[/cyan] - Years with archived versions\n"
        "  [cyan]site:github.com python[/cyan]  - Search on domain\n"
        "  [cyan]inurl:admin[/cyan]             - URL contains term\n"
        "  [cyan]filetype:pdf[/cyan]            - Filter by file type\n\n"
        "[bold yellow]✨ Special Syntax:[/bold yellow]\n"
        "  [cyan]source 2[/cyan]                - Load and summarize result 2 of the last search\n"
        "  [cyan]sources 1, 3 and 5[/cyan]      - Several results (also: sources 1-3, quelle 2)\n"
        "  [cyan]compare source 1 and 2[/cyan]  - Compare two results\n"
        "  [cyan]< question[/cyan]  - Use context only (no web search)\n"
        "  [dim]Example: \"< who is he?\" uses conversation history only[/dim]\n\n"
        "[bold yellow]📚 Examples:[/bold yellow]\n"
        "  [dim]• What is Python?[/dim]\n"
        "  [dim]• email:test@gmail.com[/dim]\n"
        "  [dim]• site:github.com AI projects[/dim]\n"
        "  [dim]• remember email:admin@example.com[/dim]\n"
        "  [dim]• export (saves memory to data/exports/)[/dim]\n"
        "  [dim]• < summarize source 1[/dim]\n",
        border_style="cyan"
    ))


def _print_deleted_session_counts(stats: dict) -> None:
    """Print how many conversation entries and search results a clear removed."""
    console.print(f"  • {stats['conversation_entries']} conversation entries deleted")
    console.print(f"  • {stats['search_results']} search results deleted")


def _cmd_clear_session(agent: SearchAgent) -> None:
    """Clear session data."""
    stats = agent.clear_session()
    console.clear()
    console.print("[green][OK] Session reset:[/green]")
    _print_deleted_session_counts(stats)
    console.print(f"  • {stats['cache_files']} cache files deleted")

    # Show memory cleared if auto_clear_on_clear is enabled
    if stats.get('memory_entries', 0) > 0:
        console.print(f"  • {stats['memory_entries']} memory entries deleted")


def _cmd_show_stats(agent: SearchAgent) -> None:
    """Show agent statistics."""
    stats = agent.get_stats()
    console.print("\n[bold]Agent Statistics:[/bold]")
    console.print(json.dumps(stats, indent=2))


def _clear_agent_cache(agent: SearchAgent) -> int:
    """Clear the agent's own cache (configured directory and in-memory LRU)."""
    if agent.cache is not None:
        return agent.cache.clear()
    from core.cache import CacheManager
    return CacheManager.from_config(agent.config).clear()


def _clear_cache(agent: SearchAgent) -> None:
    """Clear the cache and report the number of deleted files."""
    count = _clear_agent_cache(agent)
    console.print(f"[green]Cache cleared: {count} files deleted[/green]")


def _cmd_clear_memory(agent: SearchAgent) -> None:
    """Clear only memory store (without session/cache)."""
    deleted_count = agent.clear_memory()
    if deleted_count > 0:
        console.print(f"[green][OK] Memory Store cleared: {deleted_count} entries removed[/green]")
    else:
        console.print("[yellow]⚠ Memory Store is already empty[/yellow]")


def _cmd_clear_all(agent: SearchAgent) -> None:
    """Clear everything: session, cache, and memory."""
    console.clear()
    console.print("[cyan]Clearing all data...[/cyan]\n")

    stats = agent.clear_session(clear_memory=True)
    console.print("[green][OK] Session cleared[/green]")
    _print_deleted_session_counts(stats)
    cache_count = stats["cache_files"] if agent.cache is not None else _clear_agent_cache(agent)
    console.print(f"[green][OK] Cache cleared: {cache_count} files deleted[/green]")
    console.print(f"[green][OK] Memory Store cleared: {stats['memory_entries']} entries deleted[/green]")

    console.print("\n[bold green]✓ All data cleared successfully![/bold green]\n")


def _print_session_counts(agent: SearchAgent) -> None:
    """Print how many conversation entries and search results the session holds."""
    console.print(f"  • {len(agent.session.conversation_history)} conversation entries")
    console.print(f"  • {len(agent.session.last_search_results)} search results")


def _has_session_conflict(agent: SearchAgent) -> bool:
    session = getattr(agent, "session", None)
    return getattr(session, "save_conflict", False) is True


def _show_session_conflict() -> None:
    console.print(
        "[yellow]Session changed or is busy. Copy unsaved answers before using "
        "/load. If the file was deleted, /clear resets history and cache and may clear memory.[/yellow]"
    )


def _cmd_save_session(agent: SearchAgent) -> None:
    """Manually save the session."""
    if agent.save_session():
        console.print("[green][OK] Session saved:[/green]")
        _print_session_counts(agent)
        console.print(f"  • File: {agent.session.session_file}", markup=False)
    elif _has_session_conflict(agent):
        _show_session_conflict()
    else:
        console.print("[red][X] Error saving session[/red]")


def _cmd_load_session(agent: SearchAgent) -> None:
    """Reload the session from disk."""
    if agent.load_session():
        console.print("[green][OK] Session loaded:[/green]")
        _print_session_counts(agent)
    else:
        console.print("[yellow]⚠ No readable saved session found. The current conversation is unchanged.[/yellow]")


def _cmd_export_memory() -> None:
    """Export a memory snapshot to file."""
    from core.memory_store import get_memory_store
    memory = get_memory_store()

    result = memory.export_memory_snapshot()

    if result.get('success'):
        console.print("[green][OK] Memory exported:[/green]")
        console.print(f"  • JSON: {result['json_file']}")
        console.print(f"  • Text: {result['txt_file']}")
        console.print(f"  • Timestamp: {result['timestamp']}")
        console.print(f"  • Total entries: {result['total_entries']}")
        console.print("\n[dim]Categories:[/dim]")
        for category, count in result['categories'].items():
            if count > 0:
                console.print(f"    • {category}: {count}")
    else:
        console.print(f"[red][X] Error exporting: {result.get('error', 'Unknown')}[/red]")


def _cmd_export_report(agent: SearchAgent, query: str) -> None:
    """Export the latest report to a .md or .txt file."""
    from core.report_exporter import export_report
    parts = query.strip().split()
    fmt = parts[1].lower() if len(parts) > 1 and parts[1].lower() in ("md", "txt") else "md"

    result = export_report(
        agent.session.conversation_history, fmt,
        full_response=getattr(agent.session, "last_full_response", None),
    )

    if result["success"]:
        console.print(f"[green][OK] Report exported ({result['format'].upper()}):[/green]")
        console.print(f"  • Saved: {result['path']}")
    else:
        console.print(f"[red][X] Export failed: {result['error']}[/red]")


def _commit_settings(agent: SearchAgent, edited: dict) -> bool:
    """Publish the new settings only after the config file has been replaced."""
    if not save_config(edited, active_config_path(), previous=agent.config):
        return False
    # Both tool registries and the adaptive agent share this top-level dict.
    # Publish only after saving, and keep their reference live.
    agent.config.update(edited)
    return True


def _cmd_settings(agent: SearchAgent) -> str | None:
    """Show the settings menu. Returns 'RESTART' if the agent should restart."""
    show_settings(agent.config)

    if not confirm("\n[cyan]Do you want to change the settings?[/cyan]", default=False):
        return None

    edited = edit_settings(deepcopy(agent.config))

    if not confirm("\n[cyan]Save settings?[/cyan]"):
        return None

    if not _commit_settings(agent, edited):
        return None

    if confirm("\n[cyan]Restart agent to apply changes?[/cyan]"):
        console.print("[yellow]Agent is restarting...[/yellow]")
        return "RESTART"  # Signal to restart agent

    console.print("[yellow]⚠ Some changes will only take effect after a restart.[/yellow]")
    return None


def _context_note(limit: int | None) -> str:
    """Context size behind a model name, highlighted if it is too small for web research."""
    if limit is None:
        return ""
    color = "yellow" if limit < SMALL_CONTEXT_WINDOW else "dim"
    return f" [{color}]({limit} tokens)[/{color}]"


def _show_models(config: dict, provider: str, current: str) -> None:
    """``/model`` without a name: the active model and the installed Ollama models."""
    local = provider == "ollama"
    installed, error = fetch_local_ollama_models(config) if local else ([], "")
    console.print(f"[cyan]Provider:[/cyan] {escape(provider)}")
    console.print(f"[cyan]Model:[/cyan]    [bold]{escape(current)}[/bold]")
    if installed:
        current_tag = with_default_tag(current)
        limits = context_limits(config, installed)
        lines = "\n".join(
            f"  {'[green]*[/green]' if with_default_tag(m) == current_tag else ' '} {escape(m)}{_context_note(limits.get(m))}"
            for m in installed
        )
        console.print(f"\n[bold cyan]Installed models:[/bold cyan]\n{lines}")
        console.print("\n[dim]Switch with: /model <name>[/dim]")
    elif error:
        console.print(f"[yellow]Could not list models: {escape(error)}[/yellow]")
    elif local:
        console.print("[yellow]No Ollama models installed.[/yellow]")


def _cmd_model(agent: SearchAgent, query: str) -> str | None:
    """Show the active model, or switch it with ``/model <name>``.

    Returns "restart" when the model was changed and saved.
    """
    llm = agent.config.get("llm", {})
    current = str(llm.get("model") or "(none)")
    provider = configured_provider(agent.config)
    parts = query.split(maxsplit=1)
    wanted = parts[1].strip() if len(parts) > 1 else ""
    if not wanted:
        _show_models(agent.config, provider, current)
        return None

    local = provider == "ollama"
    if not wanted.isprintable() or (local and not valid_model_name(wanted)):
        console.print("[red]Invalid model name.[/red]")
        return None

    current_tag = with_default_tag(current) if local else current
    wanted_tag = with_default_tag(wanted) if local else wanted
    if wanted_tag == current_tag:
        console.print(f"[yellow]Model is already {escape(current)}.[/yellow]")
        return None

    installed, error = fetch_local_ollama_models(agent.config) if local else ([], "")
    if local and not error and not is_installed(wanted, installed):
        console.print(
            f"[red]Model '{wanted}' is not installed.[/red] "
            f"[dim]Run: ollama pull {wanted}[/dim]"
        )
        return None
    if error:
        console.print(f"[yellow]Could not verify the model. {escape(error)}[/yellow]")

    edited = {**agent.config, "llm": {**llm, "model": wanted}}
    if not _commit_settings(agent, edited):
        return None
    limit = context_limits(edited, [wanted]).get(wanted) if local else None
    if limit and limit < SMALL_CONTEXT_WINDOW:
        console.print(
            f"[yellow]This model reads at most {limit} tokens at once. "
            "Long pages and many sources do not fit.[/yellow]"
        )
    console.print(f"[green]Model changed: {escape(current)} → {escape(wanted)}. Agent is restarting...[/green]")
    return "restart"


def _cmd_restart(agent: SearchAgent) -> bool:
    """Offer to save the session before the agent restarts."""
    console.print("[yellow]Agent is restarting...[/yellow]")

    if confirm("[cyan]Save session before restart?[/cyan]"):
        if not agent.save_session():
            if _has_session_conflict(agent):
                _show_session_conflict()
            console.print("[red]Session save failed. Restart cancelled to keep the current conversation.[/red]")
            return False
        console.print("[green][OK] Session saved[/green]")
    return True


# Commands that only call ``handler(agent)``. Handlers are stored by name and
# looked up at call time, so a replaced module attribute (tests) takes effect.
_AGENT_COMMANDS = {
    "clear": "_cmd_clear_session",
    "stats": "_cmd_show_stats",
    "status": "show_context_status",
    "clear-cache": "_clear_cache",
    "clear-memory": "_cmd_clear_memory",
    "memory-clear": "_cmd_clear_memory",
    "clear-all": "_cmd_clear_all",
    "save": "_cmd_save_session",
    "load": "_cmd_load_session",
}


def _handle_interactive_command(agent: SearchAgent, query: str) -> str | None:
    """
    Handle built-in interactive commands.

    Returns:
        "exit" to leave the loop, "restart" to restart the agent,
        "handled" if a command was processed, or None for normal queries.
    """
    command = query.lower()

    if command in ["exit", "quit"]:
        console.print("[yellow]Goodbye![/yellow]")
        return "exit"

    # "hilfe" is the German help keyword (kept to parse German user input)
    if command in ["help", "hilfe", "?"]:
        _print_help()
        return "handled"

    if command.split(maxsplit=1)[0:1] in (["help"], ["hilfe"]):
        _print_command_help(query.split(maxsplit=1)[1])
        return "handled"

    if not command:
        _print_command_list()
        return "handled"

    handler_name = _AGENT_COMMANDS.get(command)
    if handler_name:
        try:
            globals()[handler_name](agent)
        except RevisionConflict:
            _show_session_conflict()
        except OSError:
            console.print("[red]The command could not finish. Check file permissions and available disk space.[/red]")
        return "handled"

    # "speichere ab" is the German export keyword (kept to parse German user input)
    if command in ["export", "export-memory", "speichere ab"]:
        _cmd_export_memory()
        return "handled"

    if command.startswith("export-report"):
        _cmd_export_report(agent, query)
        return "handled"

    if command == "settings":
        if _cmd_settings(agent) == "RESTART":
            return "restart"
        return "handled"

    if command == "restart":
        return "restart" if _cmd_restart(agent) else "handled"

    if command == "model" or command.startswith("model "):
        return _cmd_model(agent, query) or "handled"

    if command == "plugins":
        show_plugins()
        return "handled"

    # Plugin commands come last: a plugin can never replace a built-in command.
    if run_plugin_command(query):
        return "handled"

    return None

