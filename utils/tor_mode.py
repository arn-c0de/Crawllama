"""Tor mode: route every outbound web request through a Tor SOCKS5 proxy.

When Tor mode is enabled (``TOR_MODE=1`` or the ``tor`` section in
``config.json``), all outbound HTTP(S) traffic — crawler, RAG/tool fetches,
OSINT lookups and cloud LLM calls — must go through the configured Tor
SOCKS proxy. Enforcement is layered (defense in depth):

1. Process environment: :func:`activate` exports ``HTTP_PROXY`` /
   ``HTTPS_PROXY`` / ``ALL_PROXY`` pointing at the Tor SOCKS proxy.
   ``requests`` (including the Wikimedia client) honors
   these for each call, so plain ``requests.get(...)`` call sites are covered
   without per-call wiring. Local Ollama is exempted by its own client.
2. Explicit wiring where environment variables cannot reach:
   aiohttp sessions use :func:`aiohttp_connector`, DDGS metasearch uses
   :func:`ddgs_proxy` (plus the ``DDGS_PROXY`` env var), cloud LLM SDKs use
   :func:`sdk_http_client`, and ``SafeFetcher`` passes
   :func:`requests_proxies` explicitly.
3. DNS: the proxy URL uses the ``socks5h`` scheme and SOCKS connectors use
   remote DNS, so hostnames resolve at the Tor exit, never locally. Code that
   would resolve locally (SSRF pre-resolution, reverse DNS) checks
   :func:`is_tor_enabled` and skips the local lookup.

The failure mode is closed: if SOCKS support is missing or Tor is
unreachable, requests fail — they never fall back to a direct connection.
"""
import ipaddress
import os
import re
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from threading import RLock

from utils.logger import Logger

logger = Logger.get(__name__)

# Environment variables (take precedence over config.json)
ENV_TOR_MODE = "TOR_MODE"
ENV_SOCKS_HOST = "TOR_SOCKS_HOST"
ENV_SOCKS_PORT = "TOR_SOCKS_PORT"

DEFAULT_SOCKS_HOST = "127.0.0.1"
DEFAULT_SOCKS_PORT = 9050

# Official Tor Project endpoint that reports whether the request arrived
# through a Tor exit node.
TOR_CHECK_URL = "https://check.torproject.org/api/ip"
TOR_CHECK_TIMEOUT = 30  # seconds; circuits can be slow to build

# Hosts/networks that stay direct: this traffic never leaves the machine or
# LAN, and Tor exits cannot route back into it anyway.
_LOCAL_NETWORKS = tuple(
    ipaddress.ip_network(network) for network in (
        "10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16", "169.254.0.0/16",
        "fc00::/7", "fe80::/10",
    )
)

_TRUE_VALUES = frozenset({"1", "true", "yes", "on"})
_HOST_LABEL = re.compile(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?", re.ASCII | re.IGNORECASE)

# Proxy-related variables exported by activate() and restored by deactivate().
_MANAGED_ENV_VARS = (
    "HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY", "NO_PROXY",
    "http_proxy", "https_proxy", "all_proxy", "no_proxy",
    "DDGS_PROXY",
)


class TorError(Exception):
    """Base error for Tor mode."""


class TorConfigurationError(TorError):
    """Tor mode is misconfigured or a required dependency is missing."""


class TorUnavailableError(TorError):
    """Tor mode is enabled but the Tor network is not reachable."""


@dataclass(frozen=True)
class TorConfig:
    """Resolved Tor mode configuration."""

    enabled: bool = False
    socks_host: str = DEFAULT_SOCKS_HOST
    socks_port: int = DEFAULT_SOCKS_PORT

    @property
    def proxy_url(self) -> str:
        """SOCKS proxy URL with remote DNS (socks5h = resolve at the exit)."""
        host = self.socks_host
        literal = host[1:-1] if host.startswith("[") and host.endswith("]") else host
        try:
            address = ipaddress.ip_address(literal)
        except ValueError:
            if len(host) > 253 or not all(_HOST_LABEL.fullmatch(label) for label in host.removesuffix(".").split(".")):
                raise TorConfigurationError("Invalid Tor SOCKS host") from None
        else:
            if isinstance(address, ipaddress.IPv6Address) and address.scope_id is not None:
                raise TorConfigurationError("Tor SOCKS IPv6 hosts must be configured without a scope ID")
            host = f"[{address}]" if address.version == 6 else str(address)
        return f"socks5h://{host}:{self.socks_port}"


# Module state: the configuration applied by activate(), the precomputed
# proxy mapping (requests_proxies() runs on every fetch), plus the environment
# values activate() replaced (so deactivate() can restore them, mainly tests).
_active_config: TorConfig | None = None
_active_proxies: dict[str, str] = {}
_active_verified = False
_saved_env: dict[str, str | None] = {}
_scope_lock = RLock()
_scope_users = 0
_scope_owns_activation = False


def _env_flag(name: str) -> bool | None:
    """Read a boolean env var; None if unset/empty."""
    value = os.getenv(name)
    if not (value and value.strip()):
        return None
    return value.strip().lower() in _TRUE_VALUES


def load_tor_config(app_config: dict | None = None) -> TorConfig:
    """Build a :class:`TorConfig` from environment variables and config.json.

    Environment variables (``TOR_MODE``, ``TOR_SOCKS_HOST``,
    ``TOR_SOCKS_PORT``) take precedence over the ``tor`` section of the
    application config.

    Raises:
        TorConfigurationError: If the SOCKS port is not a valid port number.
    """
    tor_section = (app_config or {}).get("tor", {})

    env_enabled = _env_flag(ENV_TOR_MODE)
    enabled = env_enabled if env_enabled is not None else bool(tor_section.get("enabled", False))

    host = os.getenv(ENV_SOCKS_HOST) or tor_section.get("socks_host") or DEFAULT_SOCKS_HOST
    raw_port = os.getenv(ENV_SOCKS_PORT) or tor_section.get("socks_port") or DEFAULT_SOCKS_PORT

    try:
        port = int(raw_port)
        if not 1 <= port <= 65535:
            raise ValueError
    except (TypeError, ValueError):
        raise TorConfigurationError(f"Invalid Tor SOCKS port: {raw_port!r}") from None

    return TorConfig(enabled=enabled, socks_host=host.strip(), socks_port=port)


def activate(config: TorConfig) -> None:
    """Configure process-wide Tor routing before verifying the SOCKS endpoint.

    Exports proxy environment variables so that every ``requests``-based call
    site (including third-party libraries) routes through Tor, and records the
    configuration for the explicit integration points (aiohttp, DDGS, SDKs).
    """
    global _active_config, _active_proxies, _active_verified

    if not config.enabled:
        raise TorConfigurationError("activate() called with a disabled TorConfig")
    endpoint = config.proxy_url

    with _scope_lock:
        if _scope_users:
            raise TorConfigurationError("Cannot change Tor routing while network operations are active")
        # Snapshot once so a second activation cannot save Tor's own proxy
        # variables as the original environment.
        if _active_config is None:
            _save_env()

        for var in ("HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY"):
            os.environ[var] = endpoint
            os.environ[var.lower()] = endpoint
        os.environ["NO_PROXY"] = ""
        os.environ["no_proxy"] = ""
        os.environ["DDGS_PROXY"] = endpoint

        _active_verified = False
        _active_proxies = {"http": endpoint, "https": endpoint}
        _active_config = config
        logger.info("Tor routing configured via %s", endpoint)


def deactivate() -> None:
    """Disable Tor mode and restore the previous proxy environment."""
    global _active_config, _active_proxies, _active_verified
    with _scope_lock:
        if _scope_users:
            raise TorConfigurationError("Cannot disable Tor routing while network operations are active")
        _restore_env()
        _active_config = None
        _active_proxies = {}
        _active_verified = False
        logger.info("Tor mode deactivated")


def _save_env() -> None:
    """Remember the proxy environment as it was before activation."""
    global _saved_env
    _saved_env = {var: os.environ.get(var) for var in _MANAGED_ENV_VARS}


def _restore_env() -> None:
    """Restore the proxy environment saved by :func:`_save_env`."""
    for var, value in _saved_env.items():
        if value is None:
            os.environ.pop(var, None)
        else:
            os.environ[var] = value
    _saved_env.clear()


def is_tor_enabled() -> bool:
    """Whether Tor mode is currently active in this process."""
    return _active_config is not None


def get_tor_config() -> TorConfig | None:
    """The active Tor configuration, or None when Tor mode is off."""
    return _active_config


def proxy_url() -> str | None:
    """The Tor SOCKS proxy URL, or None when Tor mode is off."""
    config = _active_config
    return config.proxy_url if config is not None else None


def requests_proxies() -> dict[str, str]:
    """Proxy mapping for ``requests`` calls; empty when Tor mode is off.

    Returns the shared, precomputed mapping — treat it as read-only.
    """
    return _active_proxies


def ddgs_proxy() -> str | None:
    """Proxy URL for the DDGS metasearch client; None when Tor mode is off."""
    return proxy_url()


def aiohttp_connector():
    """SOCKS connector for ``aiohttp.ClientSession``; None when Tor mode is off.

    Uses remote DNS (rdns=True) so hostnames resolve at the Tor exit.

    Raises:
        TorConfigurationError: If aiohttp-socks is not installed.
    """
    config = _active_config
    if config is None:
        return None
    try:
        from aiohttp_socks import ProxyConnector
    except ImportError:
        raise TorConfigurationError(
            "Tor mode requires the 'aiohttp-socks' package. Run: uv sync"
        ) from None
    # python-socks accepts the socks5 scheme and configures DNS separately.
    return ProxyConnector.from_url(config.proxy_url.replace("socks5h://", "socks5://", 1), rdns=True)


def sdk_http_client(client_factory=None, **options):
    """``httpx.Client`` routed through Tor for cloud LLM SDKs; None when off.

    OpenAI, Anthropic and Groq SDKs all accept an ``http_client`` argument.

    Raises:
        TorConfigurationError: If httpx SOCKS support is not installed.
    """
    config = _active_config
    if config is None:
        return None
    try:
        import httpx
        import socksio  # noqa: F401  # httpx needs it for socks5 transports
    except ImportError:
        raise TorConfigurationError(
            "Tor mode with cloud LLM providers requires 'httpx[socks]'. "
            "Run: uv sync --extra <provider>"
        ) from None
    return (client_factory or httpx.Client)(proxy=config.proxy_url, **options)


def is_local_bypass_host(hostname: str) -> bool:
    """Whether a hostname stays direct (loopback or private network) in Tor mode."""
    if hostname.lower() == "localhost":
        return True
    try:
        ip = ipaddress.ip_address(hostname)
    except ValueError:
        return False
    return ip.is_loopback or any(ip in network for network in _LOCAL_NETWORKS)


def verify_tor_connectivity(timeout: int = TOR_CHECK_TIMEOUT) -> str:
    """Verify that traffic actually exits through the Tor network.

    Fetches the Tor Project's check API through the configured proxy and
    requires it to confirm a Tor exit. Called on startup so a broken Tor
    setup fails fast instead of leaking traffic later.

    Returns:
        The observed Tor exit IP address.

    Raises:
        TorUnavailableError: If the proxy is unreachable or the response does
            not confirm a Tor exit.
        TorConfigurationError: If Tor mode is not active.
    """
    global _active_verified
    with _scope_lock:
        if _active_config is None:
            raise TorConfigurationError("verify_tor_connectivity() requires active Tor mode")
        _active_verified = False
        exit_ip = _check_tor_exit(_active_config, timeout)
        _active_verified = True
        return exit_ip


def _check_tor_exit(config: TorConfig, timeout: int) -> str:

    import requests

    from utils.http_response import request_provider

    try:
        response = request_provider(
            "GET", TOR_CHECK_URL,
            proxies=requests_proxies(),
            timeout=timeout,
            headers={"User-Agent": "CrawlLama/1.0 Tor-Check"},
        )
        response.raise_for_status()
        if response.status_code != 200:
            raise ValueError("Unexpected Tor check HTTP status")
        payload = response.json()
    except requests.RequestException as e:
        raise TorUnavailableError(
            f"Tor mode is enabled but the Tor network is unreachable via "
            f"{config.proxy_url} ({type(e).__name__}). "
            f"Is the Tor service running?"
        ) from e
    except ValueError as e:
        raise TorUnavailableError("Tor check returned an invalid response") from e

    if not isinstance(payload, dict) or payload.get("IsTor") is not True:
        raise TorUnavailableError(
            "Traffic through the configured SOCKS proxy does NOT exit via Tor. "
            "Refusing to start to prevent IP leaks."
        )

    try:
        value = payload.get("IP")
        if not isinstance(value, str):
            raise ValueError("Missing address")
        exit_ip = str(ipaddress.ip_address(value))
    except ValueError:
        raise TorUnavailableError("Tor check returned an invalid exit address") from None
    logger.info(f"Tor circuit verified: exit IP {exit_ip}")
    return exit_ip


def initialize_tor_mode(app_config: dict | None = None) -> TorConfig:
    """Load, activate and verify Tor mode from configuration (startup hook).

    No-op when Tor mode is disabled. When enabled, activates process-wide
    routing and fails fast if the Tor network cannot be confirmed.

    Returns:
        The resolved TorConfig (``enabled`` tells whether Tor mode is on).

    Raises:
        TorConfigurationError: On invalid configuration.
        TorUnavailableError: If Tor is enabled but unreachable.
    """
    global _scope_owns_activation
    config = load_tor_config(app_config)
    if not config.enabled:
        return config

    with _scope_lock:
        if _scope_users:
            if config != _active_config:
                raise TorConfigurationError("Cannot change Tor routing while network operations are active")
            if not _active_verified:
                verify_tor_connectivity()
            # A startup caller needs the routing after standalone operations exit.
            _scope_owns_activation = False
            return config
        activate(config)
        try:
            verify_tor_connectivity()
        except BaseException:
            # Never leave half-activated proxy state behind, including on interruption.
            deactivate()
            raise
    return config


@contextmanager
def verified_tor_scope(app_config: dict) -> Iterator[None]:
    """Keep a verified proxy active for a standalone network operation."""
    global _scope_users, _scope_owns_activation
    with _scope_lock:
        if not is_tor_enabled():
            _scope_owns_activation = initialize_tor_mode(app_config).enabled
        elif not _active_verified:
            verify_tor_connectivity()
        protected = is_tor_enabled()
        if protected:
            _scope_users += 1
    try:
        yield
    finally:
        if protected:
            with _scope_lock:
                _scope_users -= 1
                if _scope_users == 0 and _scope_owns_activation:
                    deactivate()
                    _scope_owns_activation = False
