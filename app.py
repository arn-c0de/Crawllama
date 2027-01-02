"""FastAPI application for CrawlLama - Production-ready API.

This module only assembles the app; the parts live in the ``api`` package:
config (``api.app_config``), middleware (``api.middleware``), startup and
security preflight (``api.startup``) and the endpoint routers
(``api.routers.*``). Importing the ``api`` package loads ``.env`` first.
"""
import argparse
import logging
import os
from contextlib import asynccontextmanager

from fastapi import FastAPI, status
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles

from _version import __version__ as VERSION
from api.middleware import audit_logger, install_middleware  # noqa: F401 - audit_logger re-exported for tests
from api.reference import api_reference
from api.routers.admin import router as admin_router
from api.routers.chats import router as chats_router
from api.routers.config import _is_compatible_config_value  # noqa: F401 - re-exported
from api.routers.config import router as config_router
from api.routers.documents import router as documents_router
from api.routers.memory import router as memory_router
from api.routers.osint import router as osint_router
from api.routers.plugins import router as plugins_router
from api.routers.query import router as query_router
from api.routers.session import router as session_router
from api.routers.system import router as system_router
from api.routers.webui import router as webui_router
from api.security_config import API_KEY, env_true, hash_api_key_for_logging  # noqa: F401 - re-exported
from api.startup import _grant_bootstrap_admin_role, shutdown, startup  # noqa: F401 - re-exported
from utils.redis_utils import SecurityStoreUnavailable

# Setup logging
logging.basicConfig(
    level=logging.INFO,
    format='%(asctime)s - %(name)s - %(levelname)s - %(message)s'
)
logger = logging.getLogger("crawllama")


@asynccontextmanager
async def lifespan(app_: FastAPI):
    """Run startup/shutdown logic (modern replacement for on_event hooks)."""
    await startup(app_)
    try:
        yield
    finally:
        await shutdown()


app = FastAPI(
    title="CrawlLama API",
    description="AI-powered web research agent with multi-hop reasoning",
    version=VERSION,
    docs_url=None,
    redoc_url=None,
    lifespan=lifespan
)
app.add_api_route("/docs", api_reference, include_in_schema=False)
app.add_api_route("/redoc", api_reference, include_in_schema=False)

# Mount static files for web interface
if env_true("CRAWLLAMA_NO_UI"):
    logger.info("Web UI is off, serving the REST API only")
else:
    try:
        app.mount("/static", StaticFiles(directory="static"), name="static")
        logger.info("Static files mounted successfully")
    except Exception as e:
        logger.warning(f"Could not mount static files: {e}")

install_middleware(app)

for _router in (
    admin_router,
    osint_router,
    plugins_router,
    session_router,
    memory_router,
    system_router,
    query_router,
    config_router,
    chats_router,
    documents_router,
    webui_router,
):
    app.include_router(_router)


@app.exception_handler(SecurityStoreUnavailable)
async def unavailable_security_store(request, exc: SecurityStoreUnavailable):
    return JSONResponse(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, content={"detail": str(exc)})


@app.exception_handler(Exception)
async def global_exception_handler(request, exc):
    """Global exception handler."""
    logger.error("Unhandled API exception (%s)", type(exc).__name__)
    return JSONResponse(
        status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
        content={"detail": "Internal server error"}
    )


if __name__ == "__main__":
    import uvicorn

    from api.server_port import find_free_port

    parser = argparse.ArgumentParser(description="CrawlLama API server")
    parser.add_argument("--no-ui", action="store_true", help="serve only the REST API, without the web UI at /")
    no_ui = parser.parse_args().no_ui
    if no_ui:
        # uvicorn imports this module again and reads the setting then.
        os.environ["CRAWLLAMA_NO_UI"] = "true"

    # Bind host is loopback by default; if overridden via env, the DEV_MODE
    # loopback guard (api.startup._enforce_dev_mode_loopback_only) refuses to
    # start when DEV_MODE is also enabled on a network-reachable host.
    host = os.getenv("CRAWLLAMA_HOST") or os.getenv("HOST") or "127.0.0.1"
    wanted_port = int(os.getenv("CRAWLLAMA_PORT") or os.getenv("PORT") or "8000")
    port = find_free_port(host, wanted_port)
    if port != wanted_port:
        print(f"Port {wanted_port} is already in use, using port {port} instead.")
    if no_ui or env_true("CRAWLLAMA_NO_UI"):
        print("Web UI:            off")
    else:
        print(f"Web UI:            http://localhost:{port}/  (turn off with --no-ui)")
    print(f"API Documentation: http://localhost:{port}/docs\n", flush=True)

    uvicorn.run(
        "app:app",
        host=host,
        port=port,
        # Chat generation and its live subscribers share process-local state.
        workers=1,
        reload=False,
        # The application logs route templates. Uvicorn's access log also
        # includes raw paths and query strings, which may contain OSINT data.
        access_log=False,
        log_level="info"
    )
