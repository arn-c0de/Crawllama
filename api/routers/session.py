"""Cache and session management endpoints."""
import asyncio

from fastapi import APIRouter, Depends, HTTPException

from api import runtime
from api.dependencies import (
    check_rate_limit,
    get_principal_id,
    verify_csrf_token,
    verify_role,
)
from api.errors import http_errors
from core.rbac_manager import Role

router = APIRouter()


async def _run_agent_session_op(method_name: str, principal_id: str):
    """Run an agent session method off the event loop, serialized with queries."""
    return await asyncio.to_thread(
        runtime.run_with_agent_lock, getattr(runtime.agent, method_name), principal_id=principal_id
    )


@router.post("/cache/clear", dependencies=[Depends(check_rate_limit), Depends(verify_csrf_token), Depends(verify_role(Role.ADMIN))])
async def clear_cache():
    """Clear application cache."""
    with http_errors("Failed to clear cache"):
        if runtime.agent and runtime.agent.cache:
            count = runtime.agent.cache.clear()
            return {"status": "success", "message": f"Cache cleared ({count} entries)"}
        else:
            return {"status": "info", "message": "No cache to clear"}


@router.get("/cache/stats", dependencies=[Depends(check_rate_limit)])
async def cache_stats():
    """Get cache statistics."""
    with http_errors("Failed to get cache stats"):
        if runtime.agent and runtime.agent.cache:
            stats = runtime.agent.cache.get_stats()
            return {
                "status": "success",
                "data": stats
            }
        else:
            return {
                "status": "info",
                "message": "No cache available",
                "data": {}
            }


@router.post("/session/clear", dependencies=[Depends(check_rate_limit), Depends(verify_csrf_token), Depends(verify_role(Role.USER))])
async def clear_session(principal_id: str = Depends(get_principal_id)):
    """Clear conversation session."""
    with http_errors("Failed to clear session"):
        if runtime.agent:
            result = await _run_agent_session_op("clear_session", principal_id)
            return {
                "status": "success",
                "message": "Session cleared",
                "data": result
            }
        else:
            return {"status": "info", "message": "No session to clear"}


@router.post("/session/save", dependencies=[Depends(check_rate_limit), Depends(verify_csrf_token), Depends(verify_role(Role.USER))])
async def save_session(principal_id: str = Depends(get_principal_id)):
    """Save current session."""
    with http_errors("Failed to save session"):
        if runtime.agent:
            if not await _run_agent_session_op("save_session", principal_id):
                raise HTTPException(status_code=500, detail="Failed to save session")
            return {
                "status": "success",
                "message": "Session saved"
            }
        else:
            return {"status": "info", "message": "No session to save"}


@router.post("/session/load", dependencies=[Depends(check_rate_limit), Depends(verify_csrf_token), Depends(verify_role(Role.USER))])
async def load_session(principal_id: str = Depends(get_principal_id)):
    """Load saved session."""
    with http_errors("Failed to load session"):
        if runtime.agent:
            if not await _run_agent_session_op("load_session", principal_id):
                raise HTTPException(status_code=409, detail="No readable saved session available")
            return {
                "status": "success",
                "message": "Session loaded"
            }
        else:
            return {"status": "info", "message": "No agent to load session into"}

