"""Plugin contract: the base class and metadata every plugin builds on."""
from __future__ import annotations

from collections.abc import Callable
from dataclasses import asdict, dataclass, field
from typing import Any


class PluginError(Exception):
    """Base class for plugin system errors."""


@dataclass
class PluginMetadata:
    """Descriptive data a plugin reports about itself.

    ``dependencies`` names other plugins (by file name, e.g. ``"base_plugin"``)
    that must be loaded first; the manager loads them on demand.
    """

    name: str
    version: str = "1.0.0"
    description: str = ""
    author: str = ""
    dependencies: list[str] = field(default_factory=list)
    enabled: bool = True

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


class Plugin:
    """Base plugin class.

    Subclasses override the hooks they need. The lifecycle is::

        __init__() -> initialize(config) -> [get_tools()/get_commands()] -> shutdown()

    Simple plugins can describe themselves with class attributes instead of
    overriding :meth:`get_metadata`::

        class Hello(Plugin):
            version = "1.2.0"
            description = "Says hello"
    """

    version: str = "1.0.0"
    description: str = ""
    author: str = ""
    dependencies: tuple[str, ...] = ()

    def __init__(self) -> None:
        self.name = self.__class__.__name__
        self.enabled = True
        self.config: dict[str, Any] = {}

    def get_metadata(self) -> PluginMetadata:
        """Describe this plugin (defaults come from the class attributes)."""
        return PluginMetadata(
            name=self.name,
            version=self.version,
            description=self.description or (self.__doc__ or "").strip().split("\n")[0],
            author=self.author,
            dependencies=list(self.dependencies),
        )

    def initialize(self, config: dict[str, Any]) -> None:
        """Receive this plugin's ``config.json`` section after loading."""
        self.config = config

    def shutdown(self) -> None:
        """Release resources before the plugin is unloaded."""

    def get_tools(self) -> list[Callable]:
        """Tool callables this plugin contributes to the agent."""
        return []

    def get_commands(self) -> dict[str, Callable]:
        """CLI commands (``name -> callable``) this plugin contributes."""
        return {}
