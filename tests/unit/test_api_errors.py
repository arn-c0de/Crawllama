"""Tests for the shared endpoint error mapping (api.errors.http_errors)."""
import pytest
from fastapi import HTTPException

from api.errors import http_errors


def test_passes_result_through():
    with http_errors("Failed"):
        value = 42
    assert value == 42


def test_http_exception_is_not_rewrapped():
    with pytest.raises(HTTPException) as exc_info:
        with http_errors("Failed"):
            raise HTTPException(status_code=503, detail="Agent not available")
    assert exc_info.value.status_code == 503
    assert exc_info.value.detail == "Agent not available"


def test_unexpected_error_becomes_fixed_500_without_leaking_text():
    with pytest.raises(HTTPException) as exc_info:
        with http_errors("Failed to list roles"):
            raise RuntimeError("secret internal detail")
    assert exc_info.value.status_code == 500
    assert exc_info.value.detail == "Failed to list roles"
    assert isinstance(exc_info.value.__cause__, RuntimeError)


def test_custom_status_code():
    with pytest.raises(HTTPException) as exc_info:
        with http_errors("Failed to load plugin", 400):
            raise RuntimeError("boom")
    assert exc_info.value.status_code == 400


def test_value_error_is_500_unless_invalid_request_given():
    with pytest.raises(HTTPException) as exc_info:
        with http_errors("Failed"):
            raise ValueError("bad")
    assert exc_info.value.status_code == 500

    with pytest.raises(HTTPException) as exc_info:
        with http_errors("Failed", invalid_request="Invalid API key request"):
            raise ValueError("bad")
    assert exc_info.value.status_code == 400
    assert exc_info.value.detail == "Invalid API key request"


@pytest.mark.parametrize("error,invalid_request", [
    (RuntimeError, None),
    (ValueError, None),
    (ValueError, "Invalid request"),
])
def test_failure_logs_exclude_exception_arguments(caplog, error, invalid_request):
    with pytest.raises(HTTPException):
        with http_errors("Operation failed", invalid_request=invalid_request):
            raise error("private-customer-data")
    assert error.__name__ in caplog.text
    assert "private-customer-data" not in caplog.text


@pytest.mark.asyncio
@pytest.mark.parametrize(("operation", "code"), [("save_session", 500), ("load_session", 409)])
async def test_session_persistence_failure_is_reported(monkeypatch, operation, code):
    from unittest.mock import AsyncMock

    from api.routers import session

    run = AsyncMock(return_value=False)
    monkeypatch.setattr(session.runtime, "agent", object())
    monkeypatch.setattr(session, "_run_agent_session_op", run)
    with pytest.raises(HTTPException) as exc_info:
        await getattr(session, operation)("owner")
    assert exc_info.value.status_code == code
    run.assert_awaited_once_with(operation, "owner")
