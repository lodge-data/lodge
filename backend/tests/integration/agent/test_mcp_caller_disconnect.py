"""An MCP client that disconnects mid-call cancels the tool call's database work.

Every MCP tool call is replayed in process as its own API request. Over HTTP a
caller that disconnects has its running statements cancelled and its
transaction rolled back (``GatewayDbBudgetMiddleware``). The MCP client leaving
must reach the replayed request the same way, or a write the client gave up on
runs to its full budget and commits.
"""

from __future__ import annotations

import asyncio
import json
import time
import uuid

import pytest
from fastapi import FastAPI
from sqlalchemy import text
from sqlalchemy.exc import OperationalError
from sqlmodel import Session

from backend.api.mcp.routes import router as mcp_router
from backend.api.mcp.tools import Tool
from backend.core.db.statement_budget import is_statement_timeout
from backend.core.middleware.gateway_db_budget import (
    GatewayDbBudgetMiddleware,
    register_database_budget_refusal,
)
from backend.tests.support.test_database import RUNTIME_ROLE

pytestmark = pytest.mark.integration

_PROBE_TABLE = "mcp_disconnect_probe"


@pytest.fixture
def probe_table(owner_engine):
    with owner_engine.begin() as connection:
        connection.execute(text(f"CREATE TABLE IF NOT EXISTS {_PROBE_TABLE} (marker text)"))
        connection.execute(text(f"GRANT SELECT, INSERT ON {_PROBE_TABLE} TO {RUNTIME_ROLE}"))
    yield
    with owner_engine.begin() as connection:
        connection.execute(text(f"DROP TABLE IF EXISTS {_PROBE_TABLE}"))


def _app(engine, seen: dict) -> FastAPI:
    app = FastAPI()
    register_database_budget_refusal(app)
    app.include_router(mcp_router, prefix="/api")

    @app.get("/api/auth/me")
    def me() -> dict:
        return {"granted_scopes": [], "granted_project_ids": []}

    @app.post("/api/probe/write")
    def write(body: dict) -> dict:
        with Session(engine) as session:
            session.execute(
                text(f"INSERT INTO {_PROBE_TABLE} (marker) VALUES (:marker)"),
                {"marker": body["marker"]},
            )
            try:
                session.execute(text("SELECT pg_sleep(30)"))
            except OperationalError as exc:
                seen["error"] = exc
                raise
            session.commit()
        return {"written": True}

    app.state.lodge_mcp_tools = {
        "probe_write": Tool(
            name="probe_write",
            method="POST",
            path="/api/probe/write",
            scopes=(),
            project_scoped=False,
            parameters=(),
            body_content_type="application/json",
            body_required=True,
        )
    }
    # Inside the app's own stack, as in production: the replayed request
    # (``outer.app``) passes through it too.
    app.add_middleware(GatewayDbBudgetMiddleware, budget_for=lambda _path: 50.0)
    return app


def test_a_disconnected_mcp_client_cancels_and_rolls_back_the_tool_write(
    engine, probe_table
) -> None:
    seen: dict = {}
    app = _app(engine, seen)
    marker = uuid.uuid4().hex
    message = {
        "jsonrpc": "2.0",
        "id": 1,
        "method": "tools/call",
        "params": {"name": "probe_write", "arguments": {"body": {"marker": marker}}},
    }
    payload = json.dumps(message).encode()

    async def drive() -> float:
        delivered = False

        async def receive() -> dict:
            nonlocal delivered
            if not delivered:
                delivered = True
                return {"type": "http.request", "body": payload, "more_body": False}
            await asyncio.sleep(0.5)
            return {"type": "http.disconnect"}

        async def send(_message: dict) -> None:
            return None

        scope = {
            "type": "http",
            "asgi": {"version": "3.0"},
            "http_version": "1.1",
            "method": "POST",
            "scheme": "http",
            "path": "/api/mcp",
            "raw_path": b"/api/mcp",
            "root_path": "",
            "query_string": b"",
            "headers": [
                (b"host", b"lodge.test"),
                (b"authorization", b"Bearer exk_" + b"a" * 48),
                (b"content-type", b"application/json"),
                (b"content-length", str(len(payload)).encode()),
            ],
            "client": ("127.0.0.1", 1),
            "server": ("lodge.test", 80),
        }
        started = time.monotonic()
        await asyncio.wait_for(app(scope, receive, send), timeout=15)
        return time.monotonic() - started

    elapsed = asyncio.run(drive())

    assert elapsed < 5
    assert is_statement_timeout(seen["error"])
    with Session(engine) as session:
        written = session.scalar(
            text(f"SELECT count(*) FROM {_PROBE_TABLE} WHERE marker = :marker"),
            {"marker": marker},
        )
    assert written == 0
