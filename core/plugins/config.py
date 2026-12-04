"""Reading the ``plugins`` section of ``config.json``."""
import json
import logging
from pathlib import Path
from typing import Any

logger = logging.getLogger("crawllama")


def load_plugin_config(config_path: str | Path) -> dict[str, dict[str, Any]]:
    """Return ``{plugin_name: settings}`` from the config file.

    A missing or unreadable file yields ``{}`` (no plugin is allowlisted);
    entries that are not objects are dropped so callers can rely on dicts.
    """
    try:
        with Path(config_path).open(encoding="utf-8") as f:
            section = json.load(f).get("plugins", {})
    except (OSError, ValueError, AttributeError) as e:
        logger.warning(f"Failed to load plugin config: {e}")
        return {}
    if not isinstance(section, dict):
        logger.warning("Ignoring plugin config: 'plugins' is not an object")
        return {}
    return {name: settings for name, settings in section.items() if isinstance(settings, dict)}


def enabled_plugin_names(config: dict[str, dict[str, Any]]) -> list[str]:
    """Names explicitly enabled (``"enabled": true``, not merely truthy)."""
    return [name for name, settings in config.items() if settings.get("enabled") is True]
