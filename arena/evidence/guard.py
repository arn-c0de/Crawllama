"""Network guard for deterministic (``pure``/``replay``) runs.

In these fixture modes an unexpected outbound connection is a hard failure — the
web must be frozen so that only code+model vary (plan §7, §20). :func:`block_network`
patches the socket layer to raise :class:`NetworkAccessError` on any connect,
optionally allowing an explicit host allowlist (e.g. a local replay server).

Loopback is *not* allowed by default: a deterministic arena scenario should not
be talking to a local Ollama either. Pass ``allow_hosts={"127.0.0.1"}`` if a
scenario legitimately needs a local fixture server.
"""

from __future__ import annotations

import ipaddress
import socket
from collections.abc import Iterator
from contextlib import contextmanager


class NetworkAccessError(RuntimeError):
    """Raised when code attempts a network connection under :func:`block_network`."""


def _host_of(address: object) -> str:
    if isinstance(address, tuple) and address:
        return str(address[0])
    return str(address)


def _resolves_locally(host: object) -> bool:
    """True for the wildcard, localhost and IP literals, which need no DNS query."""
    name = host.decode("ascii", "replace") if isinstance(host, bytes) else host
    if not name or name == "localhost":
        return True
    try:
        ipaddress.ip_address(str(name).partition("%")[0])
    except ValueError:
        return False
    return True


@contextmanager
def block_network(allow_hosts: set[str] | None = None, *, blocked: list[str] | None = None) -> Iterator[None]:
    """Block outbound connections, datagrams and DNS lookups for the duration of the block.

    Every refused host is appended to *blocked*: agent code may swallow the
    exception, and the caller still has to see that the network was touched.
    """
    allow = allow_hosts or set()
    real_connect = socket.socket.connect
    real_connect_ex = socket.socket.connect_ex
    real_create_connection = socket.create_connection
    real_sendto = socket.socket.sendto
    real_getaddrinfo = socket.getaddrinfo

    def check(address: object) -> None:
        if _host_of(address) not in allow:
            if blocked is not None:
                blocked.append(_host_of(address))
            raise NetworkAccessError(f"network access to {address!r} blocked in replay/pure mode")

    def guarded_connect(self, address, *args, **kwargs):
        check(address)
        return real_connect(self, address, *args, **kwargs)

    def guarded_connect_ex(self, address, *args, **kwargs):
        check(address)
        return real_connect_ex(self, address, *args, **kwargs)

    def guarded_create_connection(address, *args, **kwargs):
        check(address)
        return real_create_connection(address, *args, **kwargs)

    def guarded_sendto(self, data, *args):
        if args:
            check(args[-1])  # sendto(data, address) or sendto(data, flags, address)
        return real_sendto(self, data, *args)

    def guarded_getaddrinfo(host, *args, **kwargs):
        if not _resolves_locally(host):
            check((host,))
        return real_getaddrinfo(host, *args, **kwargs)

    socket.socket.sendto = guarded_sendto
    socket.getaddrinfo = guarded_getaddrinfo
    socket.socket.connect = guarded_connect
    socket.socket.connect_ex = guarded_connect_ex
    socket.create_connection = guarded_create_connection
    try:
        yield
    finally:
        socket.socket.connect = real_connect
        socket.socket.connect_ex = real_connect_ex
        socket.create_connection = real_create_connection
        socket.socket.sendto = real_sendto
        socket.getaddrinfo = real_getaddrinfo
