"""Bound downloads from HTTP endpoints and leave redirect handling to callers."""
import codecs
import re
from io import BytesIO
from urllib.parse import urlsplit

import requests
from bs4.dammit import EncodingDetector
from requests.auth import AuthBase, HTTPBasicAuth
from requests.utils import get_auth_from_url

_CHUNK_SIZE = 8192
PROVIDER_BODY_LIMIT = 4 * 1024 * 1024

# Encodings a page may declare. Python knows others that no browser accepts and
# that are slow or change the text on hostile input ("punycode", "unicode_escape").
_WEB_ENCODING_RE = re.compile(
    r"utf-8(?:-sig)?|utf-16(?:-be|-le)?|cp(?:125[0-8]|874|932|936|949|950)|iso8859-\d+|"
    r"koi8-[ru]|gb(?:2312|k|18030)|big5(?:hkscs)?|shift_jis|euc_(?:jp|kr)|iso2022_jp|mac-roman"
)


class _ExplicitAuthOnly(AuthBase):
    """Keep environment proxies and CA bundles without reading netrc credentials."""

    def __call__(self, request: requests.PreparedRequest) -> requests.PreparedRequest:
        # A truthy Session.auth stops Requests looking up netrc. Preserve
        # credentials explicitly supplied in a configured URL (e.g. Ollama).
        if "Authorization" not in request.headers and request.url:
            username, password = get_auth_from_url(request.url)
            if username or password:
                return HTTPBasicAuth(username, password)(request)
        return request


class NoRedirectSession(requests.Session):
    def __init__(self) -> None:
        super().__init__()
        self.auth = _ExplicitAuthOnly()

    def merge_environment_settings(self, url, proxies, stream, verify, cert):
        from utils import tor_mode
        from utils.proxy_validator import ProxyValidator

        settings = super().merge_environment_settings(url, dict(proxies or {}), stream, verify, cert)
        if tor_mode.is_tor_enabled():
            settings["proxies"] = tor_mode.requests_proxies()
        elif not proxies:
            settings["proxies"] = ProxyValidator.load_from_env().proxies_for_url(url)
        return settings

    def get_redirect_target(self, response: requests.Response) -> str | None:
        # Requests prepares Response.next even with allow_redirects=False.
        # Preparing it would buffer the redirect body before our size check.
        return None


def read_response_body(response: requests.Response, limit: float, error: Exception) -> bytes:
    """Read at most limit decoded bytes, irrespective of Content-Length."""
    with BytesIO() as content:
        for chunk in response.iter_content(chunk_size=_CHUNK_SIZE):
            if content.tell() + len(chunk) > limit:
                raise error
            content.write(chunk)
        return content.getvalue()


def _web_encoding(name: str | None) -> str | None:
    if not name or len(name) > 64:
        return None
    try:
        encoding = codecs.lookup(name).name
    except (LookupError, ValueError):
        return None
    if encoding in ("ascii", "iso8859-1"):
        return "cp1252"  # as browsers read it
    return encoding if _WEB_ENCODING_RE.fullmatch(encoding) else None


def response_text(response: requests.Response) -> str:
    """Decode with a supported web codec, even when the transport declares one."""
    body = getattr(response, "content", None)
    if not isinstance(body, bytes):
        return response.text

    charset = None
    for parameter in response.headers.get("Content-Type", "").split(";")[1:]:
        name, _, value = parameter.partition("=")
        if name.strip().lower() == "charset":
            charset = value.strip().strip("\"'")
    if declared := _web_encoding(charset):
        return body.decode(declared, errors="replace").removeprefix("\ufeff")

    declared = _web_encoding(EncodingDetector.find_declared_encoding(body, is_html=True))

    for encoding in filter(None, (declared, "utf-8")):
        try:
            return body.decode(encoding).removeprefix("\ufeff")
        except UnicodeDecodeError:
            continue
    return body.decode(declared or "cp1252", errors="replace")


def request_provider(method: str, url: str, *, timeout: float, **kwargs) -> requests.Response:
    """Contact a fixed provider endpoint and buffer only bounded, successful bodies."""
    target = urlsplit(url)
    if target.scheme != "https" or not target.hostname or target.username is not None:
        raise ValueError("Provider endpoints require HTTPS")
    with NoRedirectSession() as session, session.request(
        method, url, timeout=timeout, allow_redirects=False, stream=True, **kwargs
    ) as response:
        # Consume successful responses before closing the session. For other
        # statuses callers need only the headers and status code.
        response._content = (
            read_response_body(
                response, PROVIDER_BODY_LIMIT, requests.RequestException("Provider response exceeds size limit")
            )
            if response.status_code == 200 and method.upper() != "HEAD"
            else b""
        )
        return response
