"""Shared Rich console instance for the CLI.

Kept in its own module so both ``main`` and the extracted CLI helpers can
import the same console without creating an import cycle between them.
"""
from rich.console import Console
from rich.prompt import Prompt

console = Console()


def confirm(prompt: str, default: bool = True) -> bool:
    """Ask a y/n question (*prompt* is Rich markup) and return the answer."""
    answer = Prompt.ask(prompt, choices=["y", "n"], default="y" if default else "n")
    return answer.lower() == "y"
