"""Integrity checks shared by every plugin loader.

A plugin only runs if ``config.json`` lists it with ``"enabled": true`` and the
SHA-256 of its file. The caller must execute exactly the bytes returned here,
never re-read or import the file by name (that could run a different file).
"""
import hashlib
import hmac
from pathlib import Path

from core.plugins.base import PluginError
from utils.private_files import open_private_regular
from utils.units import BYTES_PER_MB

_MAX_PLUGIN_SOURCE_BYTES = 4 * BYTES_PER_MB


class PluginVerificationError(PluginError, ValueError):
    """The plugin is not allowlisted or its file does not match its sha256."""


def _read_plugin_source(path: Path) -> bytes:
    with open(path, "rb", opener=open_private_regular) as stream:
        source = stream.read(_MAX_PLUGIN_SOURCE_BYTES + 1)
    if len(source) > _MAX_PLUGIN_SOURCE_BYTES:
        raise PluginVerificationError("Plugin source exceeds 4 MiB")
    return source


def verified_plugin_source(directory: Path, name: str, settings: object) -> bytes:
    """Read an explicitly enabled plugin and return only its verified bytes."""
    if not name.isidentifier():
        raise PluginVerificationError("Invalid plugin name")
    if not isinstance(settings, dict) or settings.get("enabled") is not True:
        raise PluginVerificationError("Plugin is not enabled")
    digest = settings.get("sha256")
    if not isinstance(digest, str) or not digest.isascii() or len(digest) != 64:
        raise PluginVerificationError("Missing or invalid plugin sha256")
    source = _read_plugin_source(Path(directory) / f"{name}.py")
    if not hmac.compare_digest(hashlib.sha256(source).hexdigest(), digest.lower()):
        raise PluginVerificationError("Plugin sha256 mismatch")
    return source


def plugin_sha256(path: Path) -> str:
    """Hash a plugin file the way the config expects it (for tooling/docs)."""
    return hashlib.sha256(_read_plugin_source(path)).hexdigest()
