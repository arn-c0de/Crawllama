"""Cache and session management endpoints."""
from fastapi import APIRouter, Depends, HTTPException

from api import runtime
from api.dependencies import (
    ADMIN_WRITE,
    USER_WRITE,
    check_rate_limit,
    get_principal_id,
)
from api.errors import http_errors
from utils.private_files import RevisionConflict

router = APIRouter()


def _cache_operation(method_name: str):
    cache = getattr(runtime.agent, "cache", None)
    if cache:
        return getattr(cache, method_name)()
    return None


async def _run_agent_session_op(method_name: str, principal_id: str):
    """Run an agent session method off the event loop, serialized with queries."""
    def operation():
        # Inspect the result while the principal's session is still attached.
        agent = runtime.agent
        if agent is None:
            # Shutdown released the agent while this operation was still queued.
            raise HTTPException(status_code=503, detail="Agent is not available")
        result = getattr(agent, method_name)()
        if method_name == "save_session" and not result and agent.session.save_conflict:
            raise RevisionConflict("Session save conflict")
        return result

    try:
        return await runtime.run_agent_operation(operation, principal_id=principal_id)
    except RevisionConflict as exc:
        raise HTTPException(status_code=409, detail="Check the current saved session before retrying") from exc


@router.post("/cache/clear", dependencies=ADMIN_WRITE)
async def clear_cache():
    """Clear application cache."""
    with http_errors("Failed to clear cache"):
        count = await runtime.run_agent_operation(_cache_operation, "clear")
        if count is not None:
            return {"status": "success", "message": f"Cache cleared ({count} entries)"}
        return {"status": "info", "message": "No cache to clear"}


@router.get("/cache/stats", dependencies=[Depends(check_rate_limit)])
async def cache_stats():
    """Get cache statistics."""
    with http_errors("Failed to get cache stats"):
        stats = await runtime.run_agent_diagnostic(_cache_operation, "get_stats")
        if stats is not None:
            return {
                "status": "success",
                "data": stats
            }
        return {
            "status": "info",
            "message": "No cache available",
            "data": {}
        }


@router.post("/session/clear", dependencies=USER_WRITE)
async def clear_session(principal_id: str = Depends(get_principal_id)):
    """Clear conversation session."""
    with http_errors("Failed to clear session"):
        if not runtime.agent:
            return {"status": "info", "message": "No session to clear"}
        result = await _run_agent_session_op("clear_session", principal_id)
        return {
            "status": "success",
            "message": "Session cleared",
            "data": result
        }


@router.post("/session/save", dependencies=USER_WRITE)
async def save_session(principal_id: str = Depends(get_principal_id)):
    """Save current session."""
    with http_errors("Failed to save session"):
        if not runtime.agent:
            return {"status": "info", "message": "No session to save"}
        if not await _run_agent_session_op("save_session", principal_id):
            raise HTTPException(status_code=500, detail="Failed to save session")
        return {
            "status": "success",
            "message": "Session saved"
        }


@router.post("/session/load", dependencies=USER_WRITE)
async def load_session(principal_id: str = Depends(get_principal_id)):
    """Load saved session."""
    with http_errors("Failed to load session"):
        if not runtime.agent:
            return {"status": "info", "message": "No agent to load session into"}
        if not await _run_agent_session_op("load_session", principal_id):
            raise HTTPException(status_code=409, detail="No readable saved session available")
        return {
            "status": "success",
            "message": "Session loaded"
        }

