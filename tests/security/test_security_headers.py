"""Verify the API's response policies over HTTP and HTTPS."""
import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

# Keep direct execution from the checkout available.
sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from app import app


@pytest.mark.parametrize("path", ["/health", "/"])
@pytest.mark.parametrize("scheme", ["http", "https"])
def test_security_headers(path, scheme):
    client = TestClient(app, base_url=f"{scheme}://testserver")
    try:
        headers = client.get(path, follow_redirects=False).headers
    finally:
        client.close()

    assert headers["X-Content-Type-Options"] == "nosniff"
    assert headers["X-Frame-Options"] == "DENY"
    assert headers["X-XSS-Protection"] == "1; mode=block"
    assert headers["Referrer-Policy"] == "strict-origin-when-cross-origin"
    assert "geolocation=()" in headers["Permissions-Policy"]

    directives = {}
    for part in headers["Content-Security-Policy"].split(";"):
        if part.strip():
            name, *values = part.split()
            directives[name] = values
    assert directives["default-src"] == ["'self'"]
    assert directives["frame-ancestors"] == ["'none'"]
    assert directives["script-src"] == ["'self'"]
    if scheme == "https":
        assert "max-age=31536000" in headers["Strict-Transport-Security"]
        assert "upgrade-insecure-requests" in directives
    else:
        assert "Strict-Transport-Security" not in headers
        assert "upgrade-insecure-requests" not in directives


if __name__ == "__main__":
    sys.exit(pytest.main([__file__]))
