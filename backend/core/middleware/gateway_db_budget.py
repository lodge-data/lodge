"""Stop an API request's database work when the gateway stops waiting for it.

nginx abandons a proxied request after its location's ``proxy_read_timeout``
(``nginx/app-server.conf`` and its includes: 60 s for ``/api/``). Without a
bound of its own the handler keeps running after that, holding connections and
locks for an answer nobody can receive. When a backlog
makes reads run long, every one that passes the gateway's 504 would keep its
statements going and the load would pile up.

``GatewayDbBudgetMiddleware`` gives every request nginx proxies a database
scope (:func:`backend.core.db.statement_budget.request_db_scope`) just under
that location's deadline, and cancels the request's running statements as soon
as its caller disconnects (nginx closes the upstream connection when it gives up
or when the browser goes away). A request out of budget answers a retryable 503
(:func:`out_of_budget_response`) before nginx would answer 504.

Only HTTP requests on paths nginx proxies with a deadline are bounded. Workers,
the scheduler and other background processes never pass through here and keep
their own budgets; work a request leaves running after its response is complete
is released from the scope.
"""

from __future__ import annotations

import asyncio
import logging
import re
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import JSONResponse
from sqlalchemy.exc import OperationalError
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from backend.core.db.statement_budget import (
    RequestDbScope,
    StatementBudgetExceeded,
    is_statement_timeout,
    request_db_scope,
)

logger = logging.getLogger(__name__)

#: nginx's ``proxy_read_timeout`` for ``location /api/`` and most other API routes.
DEFAULT_GATEWAY_TIMEOUT_SECONDS = 60.0
#: The database stops this long before the gateway does, so the 503 reaches it.
GATEWAY_MARGIN_SECONDS = 5.0
#: The budget of a request on a default ``/api/`` route.
DEFAULT_DB_BUDGET_SECONDS = DEFAULT_GATEWAY_TIMEOUT_SECONDS - GATEWAY_MARGIN_SECONDS

# Each nginx location that proxies to the API (``nginx/nginx.conf``,
# ``nginx/app-server.conf`` and its includes) and its ``proxy_read_timeout``, in
# the order nginx would pick them. ``None``: a streaming location whose read
# timeout only bounds the silence between events, so no request-wide budget
# applies. Paths nginx does not proxy (static files, the SPA) match nothing.
# ``backend/tests/unit/admin/test_gateway_db_budget_nginx.py`` keeps this in step with
# the nginx config.
_LOCATION_TIMEOUTS: tuple[tuple[re.Pattern[str], float | None], ...] = (
    (re.compile(r"^/api/research/stream"), None),
    (re.compile(r"^/api/(embeds|share-links|objects|media)/"), 300.0),
    (re.compile(r"^/api/projects/[^/]+/files/upload/sessions/[^/]+/complete$"), 900.0),
    (re.compile(r"^/api/model-deployments/[^/]+/infer$"), 360.0),
    (
        re.compile(r"^/\.well-known/(mcp-registry-auth|openai-apps-challenge|glama\.json)$"),
        DEFAULT_GATEWAY_TIMEOUT_SECONDS,
    ),
    (re.compile(r"^/(api/|\.well-known/oauth-|health$|healthz/)"), DEFAULT_GATEWAY_TIMEOUT_SECONDS),
)

# Cancelling a statement opens a connection to PostgreSQL. Its own threads, so a
# cancel never queues behind the stuck request threads it is there to stop.
_CANCEL_EXECUTOR = ThreadPoolExecutor(max_workers=2, thread_name_prefix="lodge-db-cancel")


def gateway_timeout_seconds(path: str) -> float | None:
    """How long nginx waits for a request on ``path``; None when it does not bound it."""

    for pattern, timeout in _LOCATION_TIMEOUTS:
        if pattern.match(path):
            return timeout
    return None


def gateway_db_budget_seconds(path: str) -> float | None:
    """The database budget for a request on ``path``, or None when unbounded."""

    timeout = gateway_timeout_seconds(path)
    return None if timeout is None else timeout - GATEWAY_MARGIN_SECONDS


class _CallerWatch:
    """Own the server's ``receive`` so a disconnect is seen while the handler runs.

    Body messages are passed through one at a time (the queue holds one), so an
    upload keeps its backpressure. The disconnect is acted on the moment it
    arrives, whether or not the handler is reading.
    """

    def __init__(self, receive: Receive, db_scope: RequestDbScope) -> None:
        self._receive = receive
        self._db_scope = db_scope
        self._messages: asyncio.Queue[Message] = asyncio.Queue(maxsize=1)
        self._gone = False

    async def pump(self) -> None:
        while True:
            message = await self._receive()
            if message["type"] != "http.disconnect":
                await self._messages.put(message)
                continue
            self._gone = True
            if not self._messages.full():
                self._messages.put_nowait(message)
            cancelled = await asyncio.get_running_loop().run_in_executor(
                _CANCEL_EXECUTOR, self._db_scope.cancel
            )
            if cancelled:
                logger.info("Caller left; cancelled %d running database statement(s)", cancelled)
            return

    async def receive(self) -> Message:
        if self._gone and self._messages.empty():
            return {"type": "http.disconnect"}
        return await self._messages.get()


class GatewayDbBudgetMiddleware:
    def __init__(
        self,
        app: ASGIApp,
        budget_for: Callable[[str], float | None] = gateway_db_budget_seconds,
    ) -> None:
        self.app = app
        self._budget_for = budget_for

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        budget_seconds = self._budget_for(scope["path"]) if scope["type"] == "http" else None
        if budget_seconds is None:
            await self.app(scope, receive, send)
            return
        with request_db_scope(
            statement_ms=int(budget_seconds * 1000), total_seconds=budget_seconds
        ) as db_scope:
            watch = _CallerWatch(receive, db_scope)

            async def tracked_send(message: Message) -> None:
                if message["type"] == "http.response.start":
                    db_scope.response_started()
                elif message["type"] == "http.response.body" and not message.get("more_body"):
                    # The answer is complete: what runs after it (background
                    # tasks) is not this request's to bound or cancel.
                    db_scope.release()
                await send(message)

            pump = asyncio.create_task(watch.pump())
            try:
                await self.app(scope, watch.receive, tracked_send)
            finally:
                pump.cancel()
                try:
                    await pump
                except asyncio.CancelledError:
                    pass


def out_of_budget_error() -> HTTPException:
    """The retryable refusal of database work a budget or a departed caller stopped."""

    return HTTPException(
        status_code=503,
        detail="This request took longer than the request budget. Narrow it or retry shortly.",
        headers={"Retry-After": "5"},
    )


def out_of_budget_response() -> JSONResponse:
    error = out_of_budget_error()
    return JSONResponse(
        status_code=error.status_code, content={"detail": error.detail}, headers=error.headers
    )


def register_database_budget_refusal(app: FastAPI) -> None:
    """Answer database work a budget or a departed caller stopped with a retryable 503.

    Covers a statement refused before it started (the budget was spent) and one
    PostgreSQL cancelled (``statement_timeout`` or a cancel request, SQLSTATE
    57014, raised as ``OperationalError``). Starlette picks the most specific
    handler, so this one takes every ``OperationalError`` ahead of the
    ``DBAPIError`` handler in ``backend/api/library/destination_errors.py``;
    the refusals that one answers are other ``DBAPIError`` classes.
    """

    @app.exception_handler(StatementBudgetExceeded)
    async def _budget_spent(_request: Request, _exc: StatementBudgetExceeded) -> JSONResponse:
        return out_of_budget_response()

    @app.exception_handler(OperationalError)
    async def _statement_cancelled(_request: Request, exc: OperationalError) -> JSONResponse:
        if not is_statement_timeout(exc):
            raise exc
        return out_of_budget_response()


__all__ = [
    "DEFAULT_DB_BUDGET_SECONDS",
    "DEFAULT_GATEWAY_TIMEOUT_SECONDS",
    "GATEWAY_MARGIN_SECONDS",
    "GatewayDbBudgetMiddleware",
    "gateway_db_budget_seconds",
    "gateway_timeout_seconds",
    "out_of_budget_error",
    "out_of_budget_response",
    "register_database_budget_refusal",
]
