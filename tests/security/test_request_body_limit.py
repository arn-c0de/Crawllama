"""Verify the API rejects oversized request bodies before JSON parsing."""
import pytest
from httpx import ASGITransport, AsyncClient

from api.constants import MAX_REQUEST_BODY_BYTES
from app import app


@pytest.mark.asyncio
async def test_declared_oversized_body_is_rejected_without_reading():
    async def content():
        pytest.fail("The server read a body already known to be oversized")
        yield b""

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://testserver") as client:
        response = await client.post("/query", content=content(), headers={
            "Content-Length": str(MAX_REQUEST_BODY_BYTES + 1),
            "Content-Type": "application/json",
            "Origin": "http://localhost:3000",
        })

    assert response.status_code == 413
    assert response.headers["X-Content-Type-Options"] == "nosniff"


@pytest.mark.asyncio
async def test_chunked_request_cannot_exceed_body_limit():
    async def content():
        yield b" " * (MAX_REQUEST_BODY_BYTES // 2)
        yield b" " * (MAX_REQUEST_BODY_BYTES // 2 + 1)

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://testserver") as client:
        response = await client.post("/query", content=content(), headers={
            "Content-Type": "application/json",
            "Origin": "http://localhost:3000",
        })

    assert response.status_code == 413
