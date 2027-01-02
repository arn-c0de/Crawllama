"""OSINT query endpoints (operator queries and company investigation)."""
import time
from typing import Annotated

from fastapi import APIRouter, Depends, Query

from api import runtime
from api.dependencies import QUERY_ACCESS, check_rate_limit, get_principal_id
from api.errors import http_errors, require_available
from api.models import ArchiveCoverageRequest, CompanyHistoryRequest, CompanyOSINTRequest, OSINTRequest

router = APIRouter()


async def _ask_agent(query: str, principal_id: str) -> str:
    """Run a tool-enabled agent query for ``principal_id`` off the event loop."""
    def ask() -> str:
        agent = require_available(runtime.agent, "Agent not available")
        return agent.query(query, use_tools=getattr(agent, "enable_web", True))

    return await runtime.run_agent_operation(ask, principal_id=principal_id)


@router.post("/osint/query", dependencies=QUERY_ACCESS)
async def osint_query(request: OSINTRequest, principal_id: str = Depends(get_principal_id)):
    """Execute OSINT query with operators."""
    with http_errors("OSINT query failed. Please check your input and try again."):
        start_time = time.monotonic()
        answer = await _ask_agent(request.query, principal_id)

        return {
            "status": "success",
            "query": request.query,
            "answer": answer,
            "elapsed_time": time.monotonic() - start_time
        }


@router.post("/osint/company", dependencies=QUERY_ACCESS)
async def osint_company(request: CompanyOSINTRequest, principal_id: str = Depends(get_principal_id)):
    """Execute company-focused OSINT query using natural input."""
    with http_errors("Company OSINT query failed. Please check your input and try again."):
        start_time = time.monotonic()
        query_parts = [f"analyze company {request.company_name}"]

        if request.country:
            query_parts.append(f"country:{request.country}")
        if request.region:
            query_parts.append(f"region:{request.region}")
        if request.language:
            query_parts.append(f"lang:{request.language}")

        synthesized_query = " ".join(query_parts)
        answer = await _ask_agent(synthesized_query, principal_id)

        return {
            "status": "success",
            "company_name": request.company_name,
            "query": synthesized_query,
            "answer": answer,
            "elapsed_time": time.monotonic() - start_time
        }


async def _ask_archive(request: ArchiveCoverageRequest, principal_id: str, **options) -> dict:
    """Run an archive lookup for ``principal_id`` off the event loop."""
    def ask() -> dict:
        agent = require_available(runtime.agent, "Agent not available")
        return agent.osint_flow.company_history(request.company_name, request.domain, **options)

    start_time = time.monotonic()
    data = await runtime.run_agent_operation(ask, principal_id=principal_id)
    return {
        "status": "error" if data.get("error") else "success",
        "company_name": request.company_name,
        **data,
        "elapsed_time": time.monotonic() - start_time,
    }


@router.post("/osint/company/history", dependencies=QUERY_ACCESS)
async def osint_company_history(request: CompanyHistoryRequest, principal_id: str = Depends(get_principal_id)):
    """Compare archived versions of a company's website and return a timeline of changes."""
    with http_errors("Company history failed. Please check your input and try again."):
        return await _ask_archive(request, principal_id, from_year=request.from_year, to_year=request.to_year)


@router.get("/osint/company/history/coverage", dependencies=[Depends(check_rate_limit)])
async def osint_company_history_coverage(
    request: Annotated[ArchiveCoverageRequest, Query()], principal_id: str = Depends(get_principal_id),
):
    """List in which years a company's website was archived, without loading pages."""
    with http_errors("Archive coverage failed. Please check your input and try again."):
        return await _ask_archive(request, principal_id, coverage=True)
