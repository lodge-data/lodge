"""An API request's database work stops with the gateway; worker work does not."""

from __future__ import annotations

import asyncio
import threading
import time
from collections.abc import Iterator

import httpx
import pytest
from fastapi import BackgroundTasks, FastAPI
from fastapi.responses import StreamingResponse
from sqlalchemy import text
from sqlalchemy.exc import OperationalError
from sqlmodel import Session
from starlette.types import ASGIApp

from backend.api.library.destination_errors import register_destination_refusal
from backend.core.db.statement_budget import (
    StatementBudgetExceeded,
    is_statement_timeout,
    request_db_scope,
)
from backend.core.middleware.gateway_db_budget import (
    GatewayDbBudgetMiddleware,
    register_database_budget_refusal,
)

pytestmark = pytest.mark.integration

#: Stands in for the 55 s production budget so the tests run in seconds.
BUDGET_SECONDS = 1.0


def _app(engine, budget_seconds: float = BUDGET_SECONDS) -> tuple[ASGIApp, dict]:
    seen: dict = {}
    app = FastAPI()
    register_destination_refusal(app)
    register_database_budget_refusal(app)

    @app.get("/api/slow")
    def slow() -> dict:
        with Session(engine) as session:
            session.execute(text("SELECT pg_sleep(30)"))
        return {"finished": True}

    @app.get("/api/held")
    def held() -> dict:
        started = time.monotonic()
        with Session(engine) as session:
            try:
                session.execute(text("SELECT pg_sleep(30)"))
            except OperationalError as exc:
                seen["error"] = exc
                seen["seconds"] = time.monotonic() - started
                session.rollback()
                try:
                    session.execute(text("SELECT 1"))
                except StatementBudgetExceeded as after:
                    seen["after"] = after
                raise
        return {"finished": True}

    @app.get("/api/with-background")
    def with_background(tasks: BackgroundTasks) -> dict:
        def follow_up() -> None:
            with Session(engine) as session:
                seen["background"] = session.scalar(text("SELECT 1 FROM pg_sleep(1.5)"))

        tasks.add_task(follow_up)
        return {"queued": True}

    @app.get("/api/stream")
    def stream() -> StreamingResponse:
        def chunks() -> Iterator[bytes]:
            yield b"first\n"
            # Past the total budget: a started response is bounded per statement only.
            time.sleep(BUDGET_SECONDS + 0.3)
            with Session(engine) as session:
                yield f"{session.scalar(text('SELECT 1 FROM pg_sleep(0.1)'))}\n".encode()

        return StreamingResponse(chunks(), media_type="text/plain")

    bounded = GatewayDbBudgetMiddleware(app, budget_for=lambda _path: budget_seconds)
    return bounded, seen


async def _get(app, path: str) -> httpx.Response:
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        return await client.get(path, timeout=20)


def test_a_long_query_is_cancelled_near_the_budget_with_a_retryable_503(engine) -> None:
    app, _seen = _app(engine)

    started = time.monotonic()
    response = asyncio.run(_get(app, "/api/slow"))
    elapsed = time.monotonic() - started

    assert response.status_code == 503
    assert response.headers["Retry-After"] == "5"
    assert "request budget" in response.json()["detail"]
    assert BUDGET_SECONDS * 0.8 <= elapsed < BUDGET_SECONDS + 2


def test_a_departed_caller_cancels_the_running_query(engine) -> None:
    app, seen = _app(engine, budget_seconds=50.0)
    sent: list[dict] = []

    async def drive() -> float:
        delivered = False

        async def receive() -> dict:
            nonlocal delivered
            if not delivered:
                delivered = True
                return {"type": "http.request", "body": b"", "more_body": False}
            await asyncio.sleep(0.5)
            return {"type": "http.disconnect"}

        async def send(message: dict) -> None:
            sent.append(message)

        scope = {
            "type": "http",
            "asgi": {"version": "3.0"},
            "http_version": "1.1",
            "method": "GET",
            "scheme": "http",
            "path": "/api/held",
            "raw_path": b"/api/held",
            "root_path": "",
            "query_string": b"",
            "headers": [(b"host", b"test")],
            "client": ("127.0.0.1", 1),
            "server": ("test", 80),
        }
        started = time.monotonic()
        await asyncio.wait_for(app(scope, receive, send), timeout=15)
        return time.monotonic() - started

    elapsed = asyncio.run(drive())

    assert elapsed < 5
    assert is_statement_timeout(seen["error"])
    assert seen["seconds"] < 5
    assert isinstance(seen["after"], StatementBudgetExceeded)


def test_background_work_after_the_response_keeps_its_own_budget(engine) -> None:
    app, seen = _app(engine)

    response = asyncio.run(_get(app, "/api/with-background"))

    assert response.status_code == 200
    assert seen["background"] == 1


def test_a_started_stream_is_bounded_per_statement_not_in_total(engine) -> None:
    app, _seen = _app(engine)

    response = asyncio.run(_get(app, "/api/stream"))

    assert response.status_code == 200
    assert response.text == "first\n1\n"


def test_a_worker_thread_is_not_bounded_by_a_request_running_beside_it(engine) -> None:
    """Workers start with their own context, as dramatiq and scheduler threads do."""

    outcome: dict = {}

    def worker() -> None:
        with Session(engine) as session:
            outcome["value"] = session.scalar(text("SELECT 1 FROM pg_sleep(0.8)"))
            outcome["timeout"] = session.scalar(text("SHOW statement_timeout"))

    with request_db_scope(statement_ms=200, total_seconds=0.3) as scope:
        thread = threading.Thread(target=worker)
        thread.start()
        thread.join(timeout=10)
        scope.cancel()

    assert outcome["value"] == 1
    assert outcome["timeout"] != "200ms"


def test_a_session_outside_any_request_runs_past_the_api_budget(engine) -> None:
    with Session(engine) as session:
        started = time.monotonic()
        assert session.scalar(text("SELECT 1 FROM pg_sleep(1.2)")) == 1
    assert time.monotonic() - started >= 1.2


def test_a_connection_returned_to_the_pool_leaves_the_request(engine) -> None:
    """A later cancel of this request can never reach the next borrower's statement."""

    with request_db_scope(statement_ms=5_000, total_seconds=5) as scope:
        with Session(engine) as session:
            session.execute(text("SELECT 1"))
            dbapi_connection = session.connection().connection.dbapi_connection
            # As if a failure path had skipped the after-statement bookkeeping.
            scope._running.add(dbapi_connection)

        assert dbapi_connection not in scope._running
