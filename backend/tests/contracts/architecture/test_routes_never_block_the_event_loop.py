"""HTTP route handlers never run blocking work on the event loop.

Each API replica is one uvicorn process with one event loop. FastAPI awaits an
``async def`` handler on that loop and runs a plain ``def`` handler in its
threadpool. An ``async def`` handler that never awaits does all of its work,
synchronous database sessions included, on the loop itself, and every other
request on the replica waits behind it.

A loader writing entities a few at a time through such a handler can stall
every replica, make every other request wait, and fail the deployer's
``/healthz/ready`` probe, so no release can stage.
A slow plain ``def`` handler holds one worker thread instead of the process.

So every HTTP route the assembled app serves is either ``def``, or
``async def`` that actually awaits (``await``, ``async with``, ``async for``).
The routes come from the mounted application, so a handler is covered however
its router declares or composes it. The only exceptions are the reviewed
handlers in ``_PURE_ASYNC_ROUTES``: each does no I/O at all, so it stays on the
loop rather than queueing for a thread behind slow handlers.

An await is necessary, not sufficient: a handler that awaits once and then
does slow synchronous work still blocks the loop for that work. Reviewers own
that case; this contract refuses the shape that can never be right.
"""

from __future__ import annotations

import ast
import inspect
import textwrap
from functools import cache, wraps
from pathlib import Path

import anyio
from fastapi.routing import APIRoute

REPO_ROOT = Path(__file__).resolve().parents[4]

# "module path:function" -> why the handler is async without awaiting anything.
_PURE_ASYNC_ROUTES = {
    "backend/main.py:healthz_live": (
        "liveness must answer even when every threadpool worker is busy; returns a constant"
    ),
    "backend/api/admin/audit/__init__.py:list_audit_categories": (
        "returns the static category catalog; no I/O"
    ),
    "backend/api/admin/platform/build_info.py:get_build_info": (
        "returns build identity from loaded settings; no I/O"
    ),
    "backend/api/api_keys/scopes.py:get_scope_catalog": "returns the static scope catalog; no I/O",
    "backend/api/auth_core_routes/session.py:me": (
        "returns the user the async auth dependency already resolved; no I/O"
    ),
    "backend/api/public_openapi.py:register_public_openapi.<locals>.public_docs": (
        "returns the static Swagger UI HTML shell; no I/O"
    ),
    "backend/api/mcp/routes.py:mcp_get": "returns a constant 405; no I/O",
    "backend/api/mcp/routes.py:mcp_delete": "returns a constant 405; no I/O",
    "backend/api/notifications/subscriptions.py:list_event_types": (
        "returns the static event-type enum; no I/O"
    ),
    "backend/api/webhook_subscriptions/crud.py:list_event_types": (
        "returns the static event-type enum; no I/O"
    ),
}


def _awaits(node: ast.AsyncFunctionDef) -> bool:
    """Whether the handler's own body suspends; nested functions run elsewhere."""
    pending: list[ast.AST] = list(node.body)
    while pending:
        current = pending.pop()
        if isinstance(current, (ast.Await, ast.AsyncWith, ast.AsyncFor)):
            return True
        if isinstance(current, ast.comprehension) and current.is_async:
            return True
        for child in ast.iter_child_nodes(current):
            if not isinstance(
                child, (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda, ast.ClassDef)
            ):
                pending.append(child)
    return False


def _handler_awaits(endpoint: object) -> bool:
    """Read the layer's own code object: inspect.getsource follows __wrapped__."""
    code = endpoint.__code__  # type: ignore[attr-defined]
    node = ast.parse(textwrap.dedent(inspect.getsource(code))).body[0]
    assert isinstance(node, ast.AsyncFunctionDef), f"{code.co_qualname} is not an async def"
    return _awaits(node)


def _route_key(endpoint: object) -> str:
    """Name the layer by its code object: functools.wraps copies the wrapped __qualname__."""
    code = endpoint.__code__  # type: ignore[attr-defined]
    source_file = Path(code.co_filename).resolve()
    # Library-mounted routes (the GraphQL router) keep their absolute path.
    module = (
        source_file.relative_to(REPO_ROOT) if source_file.is_relative_to(REPO_ROOT) else source_file
    )
    return f"{module}:{code.co_qualname}"


def _wrapper_chain(endpoint: object) -> list[object]:
    """The mounted endpoint and every function its decorators wrap, outermost first."""
    chain = [endpoint]
    while hasattr(chain[-1], "__wrapped__"):
        chain.append(chain[-1].__wrapped__)
    return chain


@cache
def _async_routes() -> dict[str, bool]:
    """Every coroutine layer the app serves over HTTP, mapped to whether it awaits.

    Each layer of a decorated route counts: an async decorator that calls a
    plain ``def`` route without handing it to a thread keeps that route on the
    loop just as surely as an async handler that never awaits.
    """
    from backend.main import app

    routes: dict[str, bool] = {}
    for route in app.routes:
        if not isinstance(route, APIRoute):
            continue
        for layer in _wrapper_chain(route.endpoint):
            if not inspect.iscoroutinefunction(layer):
                continue
            key = _route_key(layer)
            if key not in routes:  # shared decorator layers are parsed once
                routes[key] = _handler_awaits(layer)
    return routes


def test_async_route_handlers_await() -> None:
    offenders = sorted(
        key
        for key, awaits in _async_routes().items()
        if not awaits and key not in _PURE_ASYNC_ROUTES
    )
    assert not offenders, (
        "These route handlers are async def but never await, so their work runs on "
        "the event loop and stalls every request on the replica. Declare them with "
        "def so FastAPI runs them in its threadpool:\n" + "\n".join(offenders)
    )


def test_pure_async_allowlist_is_current() -> None:
    routes = _async_routes()
    stale = sorted(key for key in _PURE_ASYNC_ROUTES if key not in routes or routes[key])
    assert not stale, (
        "Allowlisted handlers that are gone, now plain def, now await, or no longer "
        "mounted; remove them from _PURE_ASYNC_ROUTES:\n" + "\n".join(stale)
    )


def test_discovery_sees_the_mounted_app() -> None:
    routes = _async_routes()
    assert "backend/main.py:healthz_ready" in routes
    assert "backend/main.py:healthz_live" in routes
    # Decorator layers are discovered too, not only the innermost handler.
    page_waiter = (
        "backend/api/ontology/cohort_singleflight.py:wait_for_coalesced_page.<locals>.waiting"
    )
    assert page_waiter in routes


def test_an_async_wrapper_that_calls_a_sync_route_inline_is_refused() -> None:
    def route() -> None:
        return None

    @wraps(route)
    async def inline(*args: object, **kwargs: object) -> None:
        return route(*args, **kwargs)

    @wraps(route)
    async def offloaded(*args: object, **kwargs: object) -> None:
        return await anyio.to_thread.run_sync(route)

    assert not _handler_awaits(_wrapper_chain(inline)[0])
    assert _handler_awaits(_wrapper_chain(offloaded)[0])
