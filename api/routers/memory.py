"""Memory-store endpoints (remember / recall / stats / forget)."""

from collections.abc import Callable
from copy import deepcopy
from typing import TypeVar

from fastapi import APIRouter, Depends, HTTPException, status

from api import runtime
from api.constants import MEMORY_CATEGORY_SINGULAR
from api.dependencies import USER_WRITE, check_rate_limit, get_principal_id
from api.errors import http_errors, require_available
from api.models import ForgetRequest, MemoryRequest
from api.validation import validate_memory_category
from core.memory_store import MemoryStore, get_memory_store

router = APIRouter()
T = TypeVar("T")

# Store method name patterns per singular category ("{}" is the category name)
_METHOD_PATTERNS = {
    'remember': 'remember_{}',
    'recall': 'get_all_{}s',
    'forget': 'forget_{}',
}
# Notes have their own "add" verb instead of remember_note()
_METHOD_OVERRIDES = {('remember', 'note'): 'add_note'}


def _store_method(store: MemoryStore, action: str, category: str):
    """Resolve the memory-store method for an action on a category, or raise 400."""
    singular = MEMORY_CATEGORY_SINGULAR.get(category.lower())
    if singular is None:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Unsupported category for {action}: {category}"
        )
    name = _METHOD_OVERRIDES.get((action, singular), _METHOD_PATTERNS[action].format(singular))
    return getattr(store, name)


def _outcome(success: bool, ok: str, failed: str, **fields) -> dict:
    """Response for a store operation; *fields* sit between status and message."""
    return {
        "status": "success" if success else "failed",
        **fields,
        "message": ok if success else failed,
    }


async def _run_memory(principal_id: str, detail: str, operation: Callable[[MemoryStore], T]) -> T:
    """Resolve the caller's store inside the worker holding its file lock."""
    def run():
        require_available(runtime.memory_store, "Memory store not available")
        return operation(get_memory_store())

    with http_errors(detail):
        return await runtime.run_memory_operation(run, principal_id=principal_id)


@router.get("/memory", dependencies=[Depends(check_rate_limit)])
async def get_memory(principal_id: str = Depends(get_principal_id)):
    """Get all memory store entries."""
    data = await _run_memory(principal_id, "Failed to retrieve memory data", lambda store: deepcopy(store.get_all()))
    return {"status": "success", "data": data}


@router.post("/memory/remember", dependencies=USER_WRITE)
async def remember(request: MemoryRequest, principal_id: str = Depends(get_principal_id)):
    """Remember a value in memory store."""
    def write(store: MemoryStore):
        validate_memory_category(request.category)
        return _store_method(store, "remember", request.category)(request.value)

    success = await _run_memory(principal_id, "Failed to store memory", write)
    return _outcome(
        success, f"Remembered {request.category}: {request.value}", "Failed to remember",
        category=request.category, value=request.value,
    )


@router.get("/memory/recall/{category}", dependencies=[Depends(check_rate_limit)])
async def recall(category: str, principal_id: str = Depends(get_principal_id)):
    """Recall values from memory store by category."""
    def read(store: MemoryStore):
        validate_memory_category(category)
        return deepcopy(_store_method(store, "recall", category)())

    results = await _run_memory(principal_id, "Failed to retrieve memory", read)
    return {"status": "success", "category": category, "count": len(results), "results": results}


@router.get("/memory/stats", dependencies=[Depends(check_rate_limit)])
async def memory_stats(principal_id: str = Depends(get_principal_id)):
    """Get memory store statistics."""
    summary = await _run_memory(principal_id, "Failed to get memory statistics", lambda store: store.get_summary())
    return {"status": "success", "summary": summary}


@router.delete("/memory/forget", dependencies=USER_WRITE)
async def forget(request: ForgetRequest, principal_id: str = Depends(get_principal_id)):
    """Forget values from memory store."""
    def delete(store: MemoryStore):
        if request.category == "all":
            # Clear all memory
            success = store.clear_all()
            return _outcome(success, "All memory cleared", "Failed to clear memory")

        validate_memory_category(request.category)

        if request.value is not None:
            success = _store_method(store, 'forget', request.category)(request.value)
            return _outcome(
                success, f"Deleted {request.category}: {request.value}", "Value not found",
                category=request.category, value=request.value,
            )

        # Forget entire category
        success = store.clear_category(request.category)
        return _outcome(
            success, f"Cleared {request.category} category", "Failed to clear category",
            category=request.category,
        )

    return await _run_memory(principal_id, "Failed to delete memory data", delete)
