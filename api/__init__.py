"""API layer for CrawlLama.

Houses the FastAPI-facing building blocks that used to live inline in the
top-level ``app`` module: request/response models, stateless input validators
and shared limits/constants. ``app.py`` re-exports these names, so existing
imports such as ``from app import QueryRequest`` keep working.

The project's ``.env`` is loaded here, before any submodule runs: several of
them (``api.security_config``, and ``core.api_key_manager`` via the
dependencies) read secrets such as ``CRAWLLAMA_API_KEY`` and
``RATE_LIMIT_SECRET`` at import time. Variables already set in the process
environment take precedence over ``.env``.
"""
import os
from pathlib import Path

import dotenv

from utils.redis_utils import DEFAULT_REDIS_URL, require_local_redis, require_secure_redis_transport
from utils.secure_config import load_encrypted_api_keys
from utils.tor_mode import load_tor_config

_ROOT = Path(__file__).resolve().parent.parent
dotenv.load_dotenv(_ROOT / ".env")
load_encrypted_api_keys(_ROOT / ".encryption_key")

# Security managers may connect to Redis during router import, before the
# application lifespan can verify Tor.
from api.app_config import config  # noqa: E402

_redis_url = os.getenv("REDIS_URL") or DEFAULT_REDIS_URL
if os.getenv("SECURITY_STRICT_MODE", "false").lower() == "true":
    require_secure_redis_transport(_redis_url)
if load_tor_config(config).enabled:
    require_local_redis(_redis_url, tor_required=True)
