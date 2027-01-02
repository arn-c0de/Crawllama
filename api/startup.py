"""API startup/shutdown: security preflight checks and component wiring.

``startup`` populates :mod:`api.runtime`; every optional component falls back
to ``None`` (degraded mode) on failure. Security misconfigurations that would
expose the admin surface abort startup instead (fail closed).
"""
import asyncio
import logging
import os
import time

from fastapi import FastAPI

from api import runtime
from api.app_config import config
from api.chat_runs import drain_chat_runs
from api.security_config import (
    API_KEY,
    RATE_LIMIT_SECRET_EPHEMERAL,
    _is_loopback_host,
    derive_key_identity,
    env_true,
    is_dev_mode,
)
from api.sessions import DEFAULT_SESSIONS_DIR, PrincipalSessions
from api.worker_queue import drain_workers
from core.agent import SearchAgent
from core.agent_runtime import release_agents
from core.bootstrap import build_adaptive_system, get_health_monitoring
from core.health import print_health_summary, shutdown_monitoring
from core.langgraph_agent import MultiHopReasoningAgent, create_multihop_agent
from core.llm_client import unload_used_models
from core.memory_store import MemoryStore, get_memory_store
from core.plugins import get_plugin_manager
from core.plugins.lifecycle import load_enabled_plugins, shutdown_plugins
from core.rbac_manager import Role, get_rbac_manager
from utils.redis_rate_limiter import RedisRateLimiter
from utils.redis_utils import DEFAULT_REDIS_URL, require_local_redis
from utils.tor_mode import TorError, initialize_tor_mode, load_tor_config

logger = logging.getLogger("crawllama")

rbac_manager = get_rbac_manager()


_MIN_SECRET_LENGTH = 32
_EXAMPLE_API_KEYS = frozenset({
    "your_secure_api_key_here_min_32_chars",
    "your-strong-api-key-minimum-32-characters-long",
})
_BANNER_RULE = "=" * 60


def _log_banner(log, title: str, lines: list[str]) -> None:
    """Log *title* and *lines* between two rules with the given logger method."""
    log(_BANNER_RULE)
    log(title)
    for line in lines:
        log(line)
    log(_BANNER_RULE)


def validate_security_configuration():
    """Validate security configuration on startup.

    Reject documented placeholders and enforce minimum credentials in strict mode.
    """
    issues = []
    warnings = []

    dev_mode = is_dev_mode()
    strict_mode = env_true("SECURITY_STRICT_MODE")
    if dev_mode:
        warnings.append("⚠️  DEV_MODE is enabled - Security checks are relaxed")
        if strict_mode:
            issues.append("❌ CRAWLLAMA_DEV_MODE must be disabled in strict mode")

    api_key = os.getenv("CRAWLLAMA_API_KEY")
    if api_key and api_key.strip() in _EXAMPLE_API_KEYS:
        raise RuntimeError("CRAWLLAMA_API_KEY must be replaced with a unique, generated key")
    if not api_key:
        if strict_mode:
            issues.append("❌ CRAWLLAMA_API_KEY is required in strict mode")
        elif not dev_mode:
            warnings.append("⚠️  No CRAWLLAMA_API_KEY set - Using temporary key (insecure for production)")
    elif len(api_key.strip()) < _MIN_SECRET_LENGTH:
        issues.append(f"❌ CRAWLLAMA_API_KEY is too short (min {_MIN_SECRET_LENGTH} characters recommended)")

    if not os.getenv("ALLOWED_HOSTS"):
        warnings.append("⚠️  No ALLOWED_HOSTS set - Using defaults (configure for production)")

    if not os.getenv("ALLOWED_ORIGINS"):
        warnings.append("⚠️  No ALLOWED_ORIGINS set - Using defaults (configure for production)")

    rate_limit_secret = os.getenv("RATE_LIMIT_SECRET")
    if rate_limit_secret and rate_limit_secret.strip() == "your-secret-for-hmac-rate-limiting-minimum-32-chars":
        raise RuntimeError("RATE_LIMIT_SECRET must be replaced with a unique, generated secret")
    if not rate_limit_secret:
        warnings.append("⚠️  No RATE_LIMIT_SECRET set - Using temporary secret")
    elif len(rate_limit_secret.strip()) < _MIN_SECRET_LENGTH:
        issues.append(f"❌ RATE_LIMIT_SECRET is too short (min {_MIN_SECRET_LENGTH} characters recommended)")
    elif rate_limit_secret == api_key:
        issues.append("❌ RATE_LIMIT_SECRET must differ from CRAWLLAMA_API_KEY")

    if not os.getenv("REDIS_URL"):
        warnings.append("ℹ️  No REDIS_URL set - Using in-memory fallbacks (not distributed)")

    if issues:
        _log_banner(logger.error, "🚨 SECURITY CONFIGURATION ISSUES 🚨", issues)

    if warnings:
        _log_banner(logger.warning, "🔒 SECURITY CONFIGURATION WARNINGS", warnings)

    if not issues and not warnings:
        logger.info("✅ Security configuration validation passed")

    # In production strict mode, block startup on issues
    if strict_mode and issues:
        logger.critical("SECURITY_STRICT_MODE enabled - Blocking startup due to security issues")
        raise RuntimeError("Security configuration validation failed in strict mode")

    return len(issues) == 0


def _enforce_dev_mode_loopback_only(dev_mode: bool) -> None:
    """Refuse to start in DEV_MODE when bound to a non-loopback address.

    SECURITY (fail closed): DEV_MODE disables API-key auth, CSRF and RBAC on
    EVERY endpoint (including /admin/* and /config). That is only acceptable on
    loopback. If the configured bind host is network-reachable, a single
    env-var misconfiguration would expose the entire unauthenticated admin
    surface — so refuse to start instead.
    """
    if not dev_mode:
        return
    host = (
        os.getenv("CRAWLLAMA_HOST")
        or os.getenv("HOST")
        or os.getenv("UVICORN_HOST")
        or "127.0.0.1"
    )
    if _is_loopback_host(host):
        return
    logger.critical(
        "CRAWLLAMA_DEV_MODE is enabled but the server is configured to bind a "
        f"non-loopback host ({host}). DEV_MODE disables authentication, CSRF and "
        "RBAC and must never be network-reachable. Refusing to start — unset "
        "CRAWLLAMA_DEV_MODE for production or bind to 127.0.0.1."
    )
    raise RuntimeError("DEV_MODE must not be bound to a non-loopback host")


def _enforce_persistent_rate_limit_secret(dev_mode: bool) -> None:
    """Refuse to start outside DEV_MODE without a persistent RATE_LIMIT_SECRET.

    SECURITY (fail closed): an ephemeral RATE_LIMIT_SECRET invalidates every
    issued managed-key hash on restart and yields non-portable rate-limit
    identities. Refuse to start in production without a persistent secret.
    """
    if RATE_LIMIT_SECRET_EPHEMERAL and not dev_mode:
        logger.critical(
            "RATE_LIMIT_SECRET is not set. Refusing to start outside DEV_MODE. "
            "Set RATE_LIMIT_SECRET in the environment for a persistent secret."
        )
        raise RuntimeError("RATE_LIMIT_SECRET is required outside DEV_MODE")


def _grant_bootstrap_admin_role() -> None:
    """Grant the bootstrap key administrative privileges.

    With the secure default role now READ_ONLY, the operator's bootstrap key
    must be explicitly elevated so that admin endpoints remain reachable out
    of the box.
    """
    try:
        bootstrap_user_id = derive_key_identity(API_KEY)
        if not rbac_manager.assign_role(bootstrap_user_id, Role.ADMIN, user_info="bootstrap"):
            raise RuntimeError("The role store refused the bootstrap role")
    except Exception as e:
        logger.error("Failed to assign bootstrap admin role (%s)", type(e).__name__)
        if env_true("SECURITY_STRICT_MODE"):
            raise RuntimeError("Could not establish the bootstrap admin role") from None
    else:
        logger.info("Bootstrap API key granted ADMIN role")


def _create_redis_rate_limiter() -> RedisRateLimiter | None:
    """Initialize the Redis rate limiter; return None to fall back to in-memory limiting."""
    redis_url = os.getenv("REDIS_URL")
    if redis_url == "" or (not redis_url and env_true("SECURITY_STRICT_MODE")):
        return None
    try:
        limiter = RedisRateLimiter(redis_url=redis_url or DEFAULT_REDIS_URL)
        logger.info("Redis rate limiter initialized")
        return limiter
    except Exception as e:
        logger.warning("Failed to initialize Redis rate limiter (%s)", type(e).__name__)
        logger.warning("Falling back to in-memory rate limiting")
        return None


def _init_component(label: str, factory, default=None, fallback_note: str | None = None):
    """Run *factory*; log success, or log the error and return *default*.

    A failing optional component must not stop the API from starting.
    """
    try:
        component = factory()
    except Exception as e:
        logger.error(f"Failed to initialize {label}: {e}", exc_info=True)
        if fallback_note:
            logger.warning(fallback_note)
        return default
    logger.info(f"{label[0].upper()}{label[1:]} initialized")
    return component


def _create_health_monitoring() -> tuple:
    """Initialize health monitoring; return (system_monitor, performance_tracker) or (None, None)."""
    return _init_component("health monitoring", get_health_monitoring, default=(None, None))


def _create_memory_store() -> MemoryStore | None:
    """Initialize the memory store; return None on failure."""
    # Use the process-wide singleton: a second instance would hold its own
    # copy of memory.json and overwrite the agent's changes (and vice versa)
    return _init_component("memory store", get_memory_store)


def _create_standard_agent() -> SearchAgent | None:
    """Initialize the standard search agent; return None on failure."""
    return _init_component(
        "standard agent", lambda: SearchAgent(config=config, enable_web=True, debug=False)
    )


def _create_multihop_agent() -> MultiHopReasoningAgent | None:
    """Initialize the multi-hop reasoning agent; return None on failure."""
    return _init_component("multi-hop agent", lambda: create_multihop_agent(config))


def _create_adaptive_system(search_agent, reasoning_agent, monitor) -> tuple:
    """Initialize the Adaptive Hopping System; return (manager, processor) or (None, None)."""
    return _init_component(
        "Adaptive Hopping System",
        lambda: build_adaptive_system(config, search_agent, reasoning_agent, monitor),
        default=(None, None),
        fallback_note="API will continue without adaptive features",
    )


async def startup(app: FastAPI):
    """Initialize components on startup."""
    logger.info("Starting CrawlLama API...")

    # Tor mode must be active (and verified) before any component can make a
    # web request; an unreachable Tor network aborts startup (fail fast).
    try:
        require_local_redis(
            os.getenv("REDIS_URL") or DEFAULT_REDIS_URL, tor_required=load_tor_config(config).enabled,
        )
        tor_config = initialize_tor_mode(config)
    except TorError as e:
        logger.critical(f"Startup aborted: {e}")
        raise
    if tor_config.enabled:
        logger.info(f"Tor mode active: all web traffic routed via {tor_config.proxy_url}")

    dev_mode = is_dev_mode()

    _enforce_dev_mode_loopback_only(dev_mode)
    _enforce_persistent_rate_limit_secret(dev_mode)

    # Validate security configuration FIRST
    try:
        validate_security_configuration()
    except RuntimeError as e:
        logger.critical(f"Startup aborted: {e}")
        raise

    if not dev_mode:
        _grant_bootstrap_admin_role()

    # Store startup time for uptime calculation
    app.state.started_monotonic = time.monotonic()

    try:
        _initialize_components()
    except BaseException:
        await shutdown()
        raise


def _initialize_components() -> None:
    """Publish runtime components after startup preflight has passed."""
    runtime.redis_rate_limiter = _create_redis_rate_limiter()
    runtime.system_monitor, runtime.performance_tracker = _create_health_monitoring()
    runtime.memory_store = _create_memory_store()
    runtime.agent = _create_standard_agent()
    # One conversation session per principal (API clients never share history)
    runtime.sessions = PrincipalSessions(
        base_dir=config.get("paths", {}).get("sessions_dir", DEFAULT_SESSIONS_DIR)
    )
    runtime.multihop_agent = _create_multihop_agent()

    if not runtime.agent and not runtime.multihop_agent:
        logger.warning("WARNING: No agents initialized! API will have limited functionality.")

    runtime.adaptive_manager, runtime.adaptive_query_processor = _create_adaptive_system(
        runtime.agent, runtime.multihop_agent, runtime.system_monitor
    )

    _load_enabled_plugins()

    logger.info("CrawlLama API started successfully")


def _load_enabled_plugins() -> None:
    """Load plugins allowlisted in config.json; a broken plugin never blocks startup."""
    failed = load_enabled_plugins(get_plugin_manager, logger, lambda manager: manager.reload_config())
    if failed:
        logger.warning(f"Plugins not loaded (see log for reasons): {failed}")


def _shutdown_components() -> None:
    """Keep cleanup independent even if a component is already broken."""
    steps = []
    if runtime.redis_rate_limiter is not None:
        steps.append(("Redis rate limiter", runtime.redis_rate_limiter.close))
    if runtime.system_monitor is not None and runtime.performance_tracker is not None:
        steps.append(("final health summary", print_health_summary))
    steps.append(("monitoring", shutdown_monitoring))
    steps.append(("plugins", lambda: shutdown_plugins(get_plugin_manager, logger)))
    steps.append(("model clients", lambda: release_agents(
        runtime.agent, runtime.multihop_agent, runtime.adaptive_query_processor
    )))
    # uvicorn ends the process on SIGTERM without running atexit handlers
    steps.append(("loaded models", unload_used_models))

    for name, cleanup in steps:
        try:
            cleanup()
        except Exception as exc:
            logger.error("Shutdown failed for %s (%s)", name, type(exc).__name__)

    runtime.agent = runtime.multihop_agent = None
    runtime.adaptive_query_processor = runtime.adaptive_manager = None
    runtime.redis_rate_limiter = runtime.system_monitor = runtime.performance_tracker = None
    runtime.sessions = runtime.memory_store = None


async def shutdown() -> None:
    """Finish in-flight operations before closing their shared resources."""
    logger.info("Shutting down CrawlLama API...")
    await drain_chat_runs()
    await drain_workers()
    await asyncio.to_thread(_shutdown_components)
    logger.info("CrawlLama API shutdown complete")
