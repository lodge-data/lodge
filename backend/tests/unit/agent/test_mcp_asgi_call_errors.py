"""An unhandled route error comes back as a 500 response, not an exception.

Starlette's ServerErrorMiddleware sends a 500 and then re-raises. In process
that exception used to escape ``call_lodge`` and fail the whole MCP request,
so the client saw an unresponsive server instead of a tool error.
"""

from __future__ import annotations

import pytest
from starlette.applications import Starlette
from starlette.exceptions import HTTPException
from starlette.requests import Request
from starlette.responses import PlainTextResponse
from starlette.routing import Route

from backend.api.mcp.asgi_call import call_lodge
from backend.api.mcp.tools import _result

pytestmark = pytest.mark.unit


async def _boom(request: Request) -> PlainTextResponse:
    raise ValueError("Invalid column name: 'CustID'")


async def _ok(request: Request) -> PlainTextResponse:
    return PlainTextResponse("fine")


async def _missing(request: Request) -> PlainTextResponse:
    raise HTTPException(status_code=404, detail="Table not found")


def _outer(app: Starlette) -> Request:
    return Request(
        {
            "type": "http",
            "app": app,
            "method": "POST",
            "scheme": "http",
            "path": "/mcp",
            "query_string": b"",
            "headers": [(b"host", b"lodge.test")],
            "server": ("lodge.test", 80),
            "client": ("127.0.0.1", 1),
        }
    )


_APP = Starlette(
    routes=[
        Route("/boom", _boom, methods=["POST"]),
        Route("/ok", _ok),
        Route("/missing", _missing),
    ]
)


@pytest.mark.asyncio
async def test_route_exception_becomes_tool_error() -> None:
    response = await call_lodge(
        _outer(_APP), method="POST", path="/boom", authorization="Bearer k", body=b"{}"
    )
    assert response.status == 500
    result = _result(response)
    assert result["isError"] is True
    assert result["content"][0]["text"].startswith("HTTP 500")


@pytest.mark.asyncio
async def test_successful_route_is_unchanged() -> None:
    response = await call_lodge(_outer(_APP), method="GET", path="/ok", authorization="Bearer k")
    assert response.status == 200
    assert response.body == b"fine"


@pytest.mark.asyncio
async def test_handled_error_status_is_unchanged() -> None:
    response = await call_lodge(
        _outer(_APP), method="GET", path="/missing", authorization="Bearer k"
    )
    assert response.status == 404
    assert response.body == b"Table not found"
