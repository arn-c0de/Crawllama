"""Regression: .env must be loaded before modules read secrets at import time.

app.py used to call load_dotenv() only after api.security_config and
core.api_key_manager were imported, so CRAWLLAMA_API_KEY / RATE_LIMIT_SECRET
from .env were silently ignored. Each case runs in a fresh interpreter because
the modules under test cache these values on first import.
"""
import subprocess
import sys
import textwrap
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[2]

# Replace load_dotenv with a stub that "loads" known values, then import the
# module under test and report what it saw.
_SCRIPT = textwrap.dedent(
    """
    import os
    import dotenv

    for name in ("CRAWLLAMA_API_KEY", "RATE_LIMIT_SECRET"):
        os.environ.pop(name, None)

    def fake_load_dotenv(*args, **kwargs):
        os.environ.setdefault("CRAWLLAMA_API_KEY", "dotenv-key-0123456789abcdef0123456789")
        os.environ.setdefault("RATE_LIMIT_SECRET", "dotenv-secret")
        return True

    dotenv.load_dotenv = fake_load_dotenv

    {body}
    """
)


def _run(body: str) -> str:
    result = subprocess.run(
        [sys.executable, "-c", _SCRIPT.format(body=body)],
        cwd=PROJECT_ROOT,
        capture_output=True,
        text=True,
        timeout=60,
    )
    assert result.returncode == 0, result.stderr
    return result.stdout.strip().splitlines()[-1]


def test_security_config_sees_dotenv_values():
    out = _run(
        "import api.security_config as s\n"
        "print(s.API_KEY, s.RATE_LIMIT_SECRET_EPHEMERAL)"
    )
    assert out == "dotenv-key-0123456789abcdef0123456789 False"


def test_api_key_manager_uses_dotenv_secret():
    out = _run(
        "import api.dependencies\n"
        "from core.api_key_manager import get_api_key_manager\n"
        "print(get_api_key_manager().secret.decode())"
    )
    assert out == "dotenv-secret"
