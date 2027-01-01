"""OSINT query endpoints (operator queries and company investigation)."""
import time

from fastapi import APIRouter, Depends

from api import runtime
from api.dependencies import check_rate_limit, get_principal_id
from api.errors import http_errors, require_available
from api.models import CompanyOSINTRequest, OSINTRequest

router = APIRouter()


async def _ask_agent(query: str, principal_id: str) -> str:
    """Run a tool-enabled agent query for ``principal_id`` off the event loop."""
    def ask() -> str:
        agent = require_available(runtime.agent, "Agent not available")
        return agent.query(query, use_tools=getattr(agent, "enable_web", True))

    return await runtime.run_agent_operation(ask, principal_id=principal_id)


@router.post("/osint/query", dependencies=[Depends(check_rate_limit)])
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


@router.post("/osint/company", dependencies=[Depends(check_rate_limit)])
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
