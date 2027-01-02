"""Choose the port the API server listens on."""
import errno
import socket
import sys

PORT_ATTEMPTS = 20


def _port_is_free(host: str, port: int) -> bool:
    """Try to bind ``host:port`` the way the server will.

    Only an occupied port counts as not free. Other errors, such as an unknown
    host or a privileged port, are left for the server to report.
    """
    try:
        addresses = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM, flags=socket.AI_PASSIVE)
    except OSError:
        return True
    for family, kind, protocol, _, address in addresses:
        try:
            with socket.socket(family, kind, protocol) as probe:
                if sys.platform != "win32":
                    # Ports in TIME_WAIT are usable. On Windows this option
                    # would also allow binding a port that is in use.
                    probe.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
                if family == socket.AF_INET6:
                    probe.setsockopt(socket.IPPROTO_IPV6, socket.IPV6_V6ONLY, 1)
                probe.bind(address)
        except OSError as exc:
            if exc.errno == errno.EADDRINUSE:
                return False
    return True


def find_free_port(host: str, port: int, attempts: int = PORT_ATTEMPTS) -> int:
    """Return ``port``, or the next free one above it when it is in use.

    Returns ``port`` itself when none of the ``attempts`` ports is free, so the
    server reports the usual "address already in use" error.
    """
    if port == 0:
        return port
    for candidate in range(port, min(port + attempts, 65536)):
        if _port_is_free(host, candidate):
            return candidate
    return port
