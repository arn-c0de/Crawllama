"""Optional "stay signed in" for the web UI.

The cookie holds the API key encrypted with a key that only this server can
derive. It is HttpOnly, so no script of the page can read it. Nothing is stored
on the server: each request checks the key inside as if it had been sent in
``X-API-Key``, so a revoked or expired key ends the sign-in as well. Changing
``CRAWLLAMA_API_KEY`` makes all cookies unreadable.

Reading needs the cookie alone. Changes also need the CSRF token and the origin
check, like every other request.
"""
import base64

from cryptography.fernet import Fernet, InvalidToken
from fastapi import Request, Response

from api.security_config import API_KEY
from utils.secure_hash import hmac_sha256_hex

COOKIE_NAME = "crawllama_login"
MAX_AGE_SECONDS = 30 * 24 * 3600
_MAX_COOKIE_CHARS = 4000


def _cipher() -> Fernet:
    digest = hmac_sha256_hex("crawllama web UI login cookie", key=API_KEY.encode("utf-8"))
    return Fernet(base64.urlsafe_b64encode(bytes.fromhex(digest)[:32]))


def remember(request: Request, response: Response, api_key: str) -> None:
    """Keep this browser signed in with *api_key*."""
    response.set_cookie(
        COOKIE_NAME, _cipher().encrypt(api_key.encode("utf-8")).decode("ascii"), max_age=MAX_AGE_SECONDS,
        httponly=True, secure=request.url.scheme == "https", samesite="strict", path="/",
    )


def forget(response: Response) -> None:
    response.delete_cookie(COOKIE_NAME, path="/", httponly=True, samesite="strict")


def remembered_key(request: Request) -> str | None:
    """The API key in the request's cookie, or None without a valid one."""
    token = request.cookies.get(COOKIE_NAME)
    if not token or len(token) > _MAX_COOKIE_CHARS:
        return None
    try:
        return _cipher().decrypt(token.encode("utf-8"), ttl=MAX_AGE_SECONDS).decode("utf-8")
    except (InvalidToken, ValueError):
        return None
