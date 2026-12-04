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


@pytest.mark.asyncio
@pytest.mark.parametrize("headers", [
    [("Content-Length", "+2")],
    [("Content-Length", "0_2")],
    [("Content-Length", "2"), ("Content-Length", "3")],
    [("Content-Length", "2"), ("Transfer-Encoding", "chunked")],
])
async def test_invalid_length_is_rejected_before_body_read(headers):
    async def content():
        pytest.fail("Invalid length must be rejected before reading")
        yield b""

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://testserver") as client:
        response = await client.post("/query", content=content(), headers=[
            *headers, ("Origin", "http://localhost:3000"), ("Content-Type", "application/json"),
        ])
    assert response.status_code == 400


@pytest.mark.asyncio
@pytest.mark.parametrize("declared", ["1", "3"])
async def test_declared_length_must_match_consumed_bytes(declared):
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://testserver") as client:
        response = await client.post("/query", content=b"{}", headers={
            "Content-Length": declared, "Content-Type": "application/json", "Origin": "http://localhost:3000",
        })
    assert response.status_code == 400
    assert response.json()["detail"] == "Content-Length does not match request body."


@pytest.mark.asyncio
async def test_exact_limit_with_leading_zeroes_reaches_authentication():
    body = b"{}" + b" " * (MAX_REQUEST_BODY_BYTES - 2)
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://testserver") as client:
        response = await client.post("/query", content=body, headers={
            "Content-Length": f"00{len(body)}", "Content-Type": "application/json",
            "Origin": "http://localhost:3000",
        })
    assert response.status_code == 401
