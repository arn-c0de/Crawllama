"""The API server moves to another port when the configured one is in use."""
import socket

from api import server_port
from api.server_port import find_free_port


def test_occupied_port_is_skipped():
    with socket.socket() as busy:
        busy.bind(("127.0.0.1", 0))
        busy.listen()
        port = busy.getsockname()[1]
        assert find_free_port("127.0.0.1", port) > port


def test_wanted_port_is_kept_when_free(monkeypatch):
    monkeypatch.setattr(server_port, "_port_is_free", lambda *_: True)
    assert find_free_port("127.0.0.1", 8000) == 8000


def test_next_free_port_is_used(monkeypatch):
    monkeypatch.setattr(server_port, "_port_is_free", lambda _host, port: port == 8003)
    assert find_free_port("127.0.0.1", 8000) == 8003


def test_wanted_port_is_returned_when_none_is_free(monkeypatch):
    monkeypatch.setattr(server_port, "_port_is_free", lambda *_: False)
    assert find_free_port("127.0.0.1", 8000) == 8000
    assert find_free_port("127.0.0.1", 65535) == 65535
