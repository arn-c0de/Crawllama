"""Plugins in the interactive CLI: startup/shutdown, ``/plugins`` and plugin commands."""
import inspect
import logging
import shlex

from rich.markup import escape
from rich.table import Table

from cli.ui import console
from core.plugins import get_plugin_manager
from core.plugins.lifecycle import load_enabled_plugins, shutdown_plugins
from utils.patterns import strip_control_chars

logger = logging.getLogger(__name__)


def load_cli_plugins(config_path: str | None = None) -> None:
    """Load the plugins enabled in config.json; failures are reported, not fatal."""
    configure = None if config_path is None else (lambda manager: manager.reload_config(config_path))
    failed = load_enabled_plugins(get_plugin_manager, logger, configure)
    if failed:
        console.print(f"Plugins not loaded (see log): {', '.join(failed)}", style="yellow", markup=False)


def shutdown_cli_plugins() -> None:
    shutdown_plugins(get_plugin_manager, logger)


def restart_cli_plugins() -> None:
    """Unload everything and load again with a freshly read config (``/restart``)."""
    shutdown_cli_plugins()
    try:
        get_plugin_manager().reload_config()
    except Exception as e:
        logger.error(f"Failed to re-read plugin config: {e}")
    load_cli_plugins()


def _clean(value: object) -> str:
    """Plugin-supplied text without terminal escape sequences (OSC 52, SGR 8 ...)."""
    return strip_control_chars(str(value))


def command_arguments(command, text: str) -> list[str]:
    """Split *text* shell-style into the arguments of a plugin command.

    Raises ``ValueError`` for unbalanced quotes and ``TypeError`` when the
    arguments do not fit the command's signature.
    """
    arguments = shlex.split(text)
    try:
        inspect.signature(command).bind(*arguments)
    except ValueError:
        pass  # no introspectable signature (builtins): just try the call
    return arguments


def show_plugins() -> None:
    """``/plugins``: loaded plugins, their commands and the last load errors."""
    manager = get_plugin_manager()
    info = manager.get_all_plugin_info()
    errors = manager.get_load_errors()
    commands = manager.get_all_commands()

    if not info and not errors:
        console.print("[dim]No plugins loaded. Enable them in config.json under \"plugins\".[/dim]")
        return

    if info:
        table = Table(title="Plugins", show_lines=False)
        for column in ("Plugin", "Version", "Status", "Tools", "Commands"):
            table.add_column(column)
        for name, data in info.items():
            table.add_row(
                escape(_clean(name)),
                escape(_clean(data.get("version", ""))),
                "[green]enabled[/green]" if data.get("enabled") else "[dim]disabled[/dim]",
                str(data.get("tools_count", 0)),
                str(data.get("commands_count", 0)),
            )
        console.print(table)
    if commands:
        console.print("[bold]Plugin commands:[/bold] " + escape(_clean(", ".join(f"/{c}" for c in sorted(commands)))))
    for name, error in sorted(errors.items()):
        console.print(_clean(f"{name}: {error}"), style="red", markup=False, highlight=False)


def run_plugin_command(query: str) -> bool:
    """Run ``query`` (without the leading slash) as a plugin command.

    The first word names the command, the rest is split shell-style into
    arguments. Returns False if no plugin provides that command, so the caller
    can treat the input as a normal query.
    """
    words = query.split(maxsplit=1)
    if not words:
        return False
    name = words[0].lower()

    try:
        command = get_plugin_manager().get_all_commands().get(name)
    except Exception as e:
        logger.error(f"Failed to collect plugin commands: {e}")
        return False
    if command is None:
        return False

    try:
        args = command_arguments(command, words[1] if len(words) > 1 else "")
    except ValueError as exc:
        console.print(_clean(f"Invalid arguments for /{name}: {exc}"), style="red", markup=False)
        return True
    except TypeError:
        console.print(_clean(f"Wrong arguments for /{name}"), style="red", markup=False)
        return True

    try:
        result = command(*args)
    except Exception as e:
        logger.error(f"Plugin command /{name} failed: {e}")
        console.print(_clean(f"Plugin command /{name} failed: {e}"), style="red", markup=False)
        return True
    if result is not None:
        console.print(_clean(result), markup=False, highlight=False)
    return True
