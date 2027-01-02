"""Verify the API limits request bodies before parsing."""
import asyncio

import pytest
from httpx import ASGITransport, AsyncClient

from api import middleware
from api.constants import MAX_DOCUMENT_FILE_BYTES, MAX_REQUEST_BODY_BYTES
from app import app

ORIGIN = {"Origin": "http://localhost:3000", "Content-Type": "application/json"}


@pytest.mark.asyncio
async def test_stalled_body_times_out_and_releases_capacity(monkeypatch):
    monkeypatch.setattr(middleware, "_REQUEST_BODY_TIMEOUT", 0.05)
    monkeypatch.setattr(middleware, "_MAX_BUFFERED_BODIES", 1)
    blocked = asyncio.Event()
    seen = []

    async def content():
        yield b"{"
        seen.append("body started")
        await blocked.wait()
        yield b"}"

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://testserver") as client:
        response = await asyncio.wait_for(client.post("/query", content=content(), headers=ORIGIN), 2)
        following = await client.post("/query", json={"query": "example"}, headers=ORIGIN)

    assert seen == ["body started"]
    assert response.status_code == 408
    assert response.headers["Connection"] == "close"
    assert response.headers["X-Content-Type-Options"] == "nosniff"
    assert following.status_code == 401


@pytest.mark.asyncio
async def test_body_deadline_does_not_restart_for_each_chunk(monkeypatch):
    monkeypatch.setattr(middleware, "_REQUEST_BODY_TIMEOUT", 0.20)

    async def content():
        yield b"{"
        await asyncio.sleep(0.12)
        yield b" "
        await asyncio.sleep(0.12)
        yield b"}"

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://testserver") as client:
        response = await asyncio.wait_for(client.post("/query", content=content(), headers=ORIGIN), 2)
    assert response.status_code == 408


@pytest.mark.asyncio
async def test_saturated_body_limit_keeps_health_available_and_recovers_on_cancel(monkeypatch):
    monkeypatch.setattr(middleware, "_MAX_BUFFERED_BODIES", 1)
    stalled = asyncio.Event()
    entered = asyncio.Event()

    async def slow():
        entered.set()
        await stalled.wait()
        yield b"{}"

    async def rejected():
        pytest.fail("The server read a body while capacity was full")
        yield b""

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://testserver") as client:
        task = asyncio.create_task(client.post("/query", content=slow(), headers=ORIGIN))
        try:
            await asyncio.wait_for(entered.wait(), 2)
            assert (await client.get("/health")).status_code == 200
            response = await client.post("/query", content=rejected(), headers=ORIGIN)
            assert response.status_code == 503
            assert response.headers["Retry-After"] == "1"
        finally:
            task.cancel()
            with pytest.raises(asyncio.CancelledError):
                await task
        assert (await client.post("/query", json={"query": "example"}, headers=ORIGIN)).status_code == 401


@pytest.mark.asyncio
async def test_body_capacity_is_shared_only_by_connections_from_the_same_peer(monkeypatch):
    monkeypatch.setattr(middleware, "_MAX_BUFFERED_BODIES", 2)
    monkeypatch.setattr(middleware, "_MAX_BUFFERED_BODIES_PER_CLIENT", 1)
    entered, finish = asyncio.Event(), asyncio.Event()

    async def slow():
        entered.set()
        await finish.wait()
        yield b'{"query":"example"}'

    async def rejected():
        pytest.fail("The server read a body when the client's capacity was full")
        yield b""

    async with (
        AsyncClient(transport=ASGITransport(app=app, client=("192.0.2.1", 1)),
                    base_url="http://testserver") as first,
        AsyncClient(transport=ASGITransport(app=app, client=("::ffff:192.0.2.1", 2)),
                    base_url="http://testserver") as same,
        AsyncClient(transport=ASGITransport(app=app, client=("192.0.2.2", 1)),
                    base_url="http://testserver") as other,
    ):
        active = asyncio.create_task(first.post("/query", content=slow(), headers=ORIGIN))
        try:
            await asyncio.wait_for(entered.wait(), 2)
            response = await same.post("/query", content=rejected(), headers=ORIGIN)
            assert response.status_code == 429
            assert response.headers["Retry-After"] == "1"
            assert (await other.post("/query", json={"query": "example"}, headers=ORIGIN)).status_code == 401
        finally:
            finish.set()
            await active
        assert (await same.post("/query", json={"query": "example"}, headers=ORIGIN)).status_code == 401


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


@pytest.mark.asyncio
async def test_only_the_file_route_accepts_larger_bodies_and_checks_the_key_first():
    async def content():
        pytest.fail("The server read a file without a valid key")
        yield b""

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://testserver") as client:
        async def post(path, size):
            return (await client.post(path, content=content(), headers={**ORIGIN, "Content-Length": str(size)})).status_code

        assert await post("/documents/text", MAX_REQUEST_BODY_BYTES + 1) == 401
        assert await post("/documents/text", MAX_DOCUMENT_FILE_BYTES + 1) == 413
        assert await post("/documents", MAX_REQUEST_BODY_BYTES + 1) == 413
