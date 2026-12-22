"""The API's loaded ``config.json`` and the lock guarding writes to it.

Shared by startup (agent construction) and the routers (query, config) so
every part of the API sees the same live dict.
"""
import json
import logging
import threading

from core.model_registry import DEFAULT_OLLAMA_MODEL

logger = logging.getLogger("crawllama")

try:
    with open("config.json") as f:
        config = json.load(f)
    CONFIG_LOADED_FROM_FILE = True
except Exception as e:
    logger.error(f"Failed to load config: {e}")
    config = {
        "llm": {"model": DEFAULT_OLLAMA_MODEL},
        "cache": {"enabled": True}
    }
    # PATCH /config must never write this fallback skeleton over config.json
    CONFIG_LOADED_FROM_FILE = False

config_lock = threading.Lock()  # Thread-safe config file writes
