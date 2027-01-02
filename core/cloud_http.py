"""Transport policy for prompts and credentials sent through cloud SDKs."""
from collections.abc import Callable, Iterator
from functools import partial
from ipaddress import ip_address
from typing import TypeVar

import httpx

from utils import tor_mode
from utils.units import BYTES_PER_MB

_REPLY_LIMIT = 16 * BYTES_PER_MB
T = TypeVar("T")


class _BoundedBody(httpx.SyncByteStream):
    def __init__(self, stream: httpx.SyncByteStream, *, discard: bool = False) -> None:
        self._stream = stream
        self._discard = discard

    def __iter__(self) -> Iterator[bytes]:
        if self._discard:
            return
        received = 0
        for chunk in self._stream:
            received += len(chunk)
            if received > _REPLY_LIMIT:
                raise ValueError("Cloud LLM response exceeds size limit")
            yield chunk

    def close(self) -> None:
        self._stream.close()


def _is_loopback(host: str) -> bool:
    if host == "localhost":
        return True
    try:
        return ip_address(host).is_loopback
    except ValueError:
        return False


def _prepare_request(request: httpx.Request, *, allow_loopback_http: bool) -> None:
    url = request.url
    if url.userinfo:
        raise ValueError("Cloud LLM credentials must be configured outside the endpoint URL")
    if url.scheme != "https" and not (allow_loopback_http and url.scheme == "http" and _is_loopback(url.host)):
        raise ValueError("Cloud LLM endpoints require HTTPS")
    # With identity encoding the stream can be limited before HTTPX decodes it.
    request.headers["Accept-Encoding"] = "identity"


def _sync_body(response: httpx.Response) -> httpx.SyncByteStream:
    stream = response.stream
    if not isinstance(stream, httpx.SyncByteStream):
        raise TypeError("The cloud LLM transport policy only supports synchronous HTTP clients")
    return stream


def _limit_reply(response: httpx.Response) -> None:
    # Hide the redirect target from HTTPX before it considers following it,
    # even if a future SDK version overrides the client's redirect setting.
    if response.is_redirect:
        response.headers.pop("Location", None)
        response.headers.pop("X-Should-Retry", None)
        response.headers.pop("Content-Encoding", None)
        response.headers.pop("Content-Length", None)
        response.stream = _BoundedBody(_sync_body(response), discard=True)
        return
    if response.headers.get("Content-Encoding", "identity").strip().lower() != "identity":
        raise ValueError("Cloud LLM response used an unexpected content encoding")
    response.stream = _BoundedBody(_sync_body(response))


def build_cloud_http_client(factory: Callable[..., httpx.Client]) -> httpx.Client:
    """Keep the SDK's timeout and pooling defaults while applying our HTTP policy."""
    via_tor = tor_mode.is_tor_enabled()
    options = {
        "follow_redirects": False,
        "event_hooks": {
            "request": [partial(_prepare_request, allow_loopback_http=not via_tor)],
            "response": [_limit_reply],
        },
    }
    if via_tor:
        client = tor_mode.sdk_http_client(factory, **options)
        if client is None:
            raise tor_mode.TorConfigurationError("Tor configuration changed during cloud client setup")
        return client
    # A configured local compatibility server must never be reached via an
    # ambient HTTP proxy, which could read its unencrypted requests.
    return factory(mounts={"http://": None}, **options)


def create_cloud_sdk(sdk_class: Callable[..., T], factory: Callable[..., httpx.Client], **options) -> T:
    """Release our transport if constructing the SDK fails."""
    transport = build_cloud_http_client(factory)
    try:
        return sdk_class(http_client=transport, **options)
    except BaseException:
        transport.close()
        raise
