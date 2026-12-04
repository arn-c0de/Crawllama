"""OSINT query endpoints (operator queries and company investigation)."""
import asyncio
import time

from fastapi import APIRouter, Depends, HTTPException, status

from api import runtime
from api.dependencies import check_rate_limit, get_principal_id
from api.errors import http_errors
from api.models import CompanyOSINTRequest, OSINTRequest

router = APIRouter()


@router.post("/osint/query", dependencies=[Depends(check_rate_limit)])
async def osint_query(request: OSINTRequest, principal_id: str = Depends(get_principal_id)):
    """Execute OSINT query with operators."""
    with http_errors("OSINT query failed. Please check your input and try again.", exc_info=False):
        if not runtime.agent:
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="Agent not available"
            )

        start_time = time.time()
        answer = await asyncio.to_thread(
            runtime.run_with_agent_lock, runtime.agent.query, request.query, use_tools=True, principal_id=principal_id
        )

        return {
            "status": "success",
            "query": request.query,
            "answer": answer,
            "elapsed_time": time.time() - start_time
        }


@router.post("/osint/company", dependencies=[Depends(check_rate_limit)])
async def osint_company(request: CompanyOSINTRequest, principal_id: str = Depends(get_principal_id)):
    """Execute company-focused OSINT query using natural input."""
    with http_errors("Company OSINT query failed. Please check your input and try again.", exc_info=False):
        if not runtime.agent:
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="Agent not available"
            )

        start_time = time.time()
        query_parts = [f"analyze company {request.company_name}"]

        if request.country:
            query_parts.append(f"country:{request.country}")
        if request.region:
            query_parts.append(f"region:{request.region}")
        if request.language:
            query_parts.append(f"lang:{request.language}")

        synthesized_query = " ".join(query_parts)
        answer = await asyncio.to_thread(
            runtime.run_with_agent_lock, runtime.agent.query, synthesized_query,
            use_tools=True, principal_id=principal_id,
        )

        return {
            "status": "success",
            "company_name": request.company_name,
            "query": synthesized_query,
            "answer": answer,
            "elapsed_time": time.time() - start_time
        }
