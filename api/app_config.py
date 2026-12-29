"""The API's loaded ``config.json`` and the lock guarding writes to it.

Shared by startup (agent construction) and the routers (query, config) so
every part of the API sees the same live dict.
"""
import logging
import threading

from core.model_registry import DEFAULT_OLLAMA_MODEL
from utils.config_file import read_config

logger = logging.getLogger("crawllama")

try:
    config = read_config("config.json")
    CONFIG_LOADED_FROM_FILE = True
except (OSError, ValueError) as exc:
    logger.error("Failed to load config (%s)", type(exc).__name__)
    config = {
        "llm": {"model": DEFAULT_OLLAMA_MODEL},
        "cache": {"enabled": True}
    }
    # PATCH /config must never write this fallback skeleton over config.json
    CONFIG_LOADED_FROM_FILE = False

config_lock = threading.Lock()  # Thread-safe config file writes
