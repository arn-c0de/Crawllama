"""Contracts that the first type check of ``core`` found broken or unstated."""
import tkinter as tk

import httpx
import pytest

from core import cloud_http
from core.agent.routing import route_query
from core.health.widgets.progress_panel import DetailedProgressPanel, ProgressPanel
from core.health.widgets.status_card import DetailedStatusWidget, StatusCardWidget
from core.rbac_manager import Role


def test_roles_order_by_level_with_every_operator():
    """Only ``>=`` was defined; the others compared the names ("admin" < "user")."""
    assert Role.ADMIN > Role.USER > Role.READ_ONLY
    assert Role.READ_ONLY < Role.USER < Role.ADMIN
    assert Role.USER <= Role.ADMIN and Role.USER <= Role.USER
    assert not Role.ADMIN < Role.USER
    assert not Role.ADMIN <= Role.READ_ONLY
    assert not Role.USER > Role.USER
    assert sorted([Role.USER, Role.ADMIN, Role.READ_ONLY]) == [Role.READ_ONLY, Role.USER, Role.ADMIN]


@pytest.mark.parametrize("widget", [StatusCardWidget, DetailedStatusWidget, DetailedProgressPanel, ProgressPanel])
def test_widgets_keep_the_tk_update_method(widget):
    """A widget's own ``update(summary)`` made Tk's ``widget.update()`` a TypeError
    (or, on the simple panel, counted a test that never ran)."""
    assert widget.update is tk.Misc.update


def test_route_query_without_agent_names_the_missing_agent():
    with pytest.raises(ValueError, match="SearchAgent"):
        route_query(None, None, "What is the capital of France?", memory_commands=False)


def test_reply_limit_refuses_an_async_body():
    """The limiter is synchronous: wrapped around an async body it could not be read at all."""

    class AsyncBody(httpx.AsyncByteStream):
        async def __aiter__(self):
            yield b"data"

    response = httpx.Response(200, stream=AsyncBody())
    with pytest.raises(TypeError, match="synchronous"):
        cloud_http._limit_reply(response)
