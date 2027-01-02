"""Verify the API's response policies over HTTP and HTTPS."""
import os
import re
import subprocess
import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from httpx import ASGITransport, AsyncClient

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


def test_the_web_ui_can_be_turned_off():
    code = """
from fastapi.testclient import TestClient
from app import app
client = TestClient(app)
page = client.get("/")
assert page.json()["docs"] == "/docs"
assert client.get("/static/css/base.css").status_code == 404
assert client.get("/docs").status_code == 200
assert client.get("/api").status_code == 200
"""
    result = subprocess.run(
        [sys.executable, "-c", code], cwd=Path(__file__).resolve().parents[2], capture_output=True, text=True,
        timeout=60, env={**os.environ, "CRAWLLAMA_NO_UI": "true", "CRAWLLAMA_TESTING": "true"},
    )
    assert result.returncode == 0, result.stderr


def test_only_static_files_may_be_kept_by_the_browser():
    client = TestClient(app)
    try:
        first = client.get("/static/js/app.js")
        again = client.get("/static/js/app.js", headers={"If-None-Match": first.headers["ETag"]})
        others = [client.get(path) for path in ("/static/missing.js", "/webui/state")]
        page = client.get("/").text
    finally:
        client.close()
    assert (first.status_code, again.status_code) == (200, 304)
    assert first.headers["Cache-Control"] == again.headers["Cache-Control"] == "no-cache"
    assert all(response.headers["Cache-Control"] == "no-store" for response in others)
    # Loaded together with the page instead of one after the other.
    scripts = Path(__file__).resolve().parents[2] / "static/js"
    for script in scripts.rglob("*.js"):
        assert f'"/static/js/{script.relative_to(scripts).as_posix()}"' in page


@pytest.mark.asyncio
@pytest.mark.parametrize("path", ["/docs", "/redoc"])
async def test_api_reference_uses_only_local_resources(path):
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://localhost") as client:
        response = await client.get(path)
    assert response.status_code == 200
    assert 'href="/openapi.json"' in response.text
    assert "GET /health" in re.sub(r"<[^>]+>", "", response.text)
    assert "<script" not in response.text
    assert "https://" not in response.headers["Content-Security-Policy"]


if __name__ == "__main__":
    sys.exit(pytest.main([__file__]))
