"""Answer database refusals that reach a route as plain HTTP errors.

The database places a new asset when its transaction commits and refuses a
named folder the caller cannot use; that answers 404 on every route that
creates assets. The protected-input guard refuses a write that would change
who holds access keys (a followed link, an archived or retyped record) unless
the writer holds key authority; that answers 403 with the guard's reason.
A write reaching the database while an administrator views as someone is
refused by the read-only transaction; that answers 403 saying so.
"""

from __future__ import annotations

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from sqlalchemy.exc import DBAPIError

from backend.core.middleware.view_as_context import active_view_as, read_only_detail

DESTINATION_REFUSED = "Destination folder not found"
PROTECTED_INPUT_REFUSED = "Changing protected "


def is_destination_refusal(exc: DBAPIError) -> bool:
    orig = exc.orig
    return getattr(orig, "pgcode", None) == "42501" and DESTINATION_REFUSED in str(orig)


def is_protected_input_refusal(exc: DBAPIError) -> bool:
    orig = exc.orig
    return getattr(orig, "pgcode", None) == "42501" and str(orig).startswith(
        PROTECTED_INPUT_REFUSED
    )


def is_read_only_refusal(exc: DBAPIError) -> bool:
    return getattr(exc.orig, "pgcode", None) == "25006"


def _refusal_reason(exc: DBAPIError) -> str:
    """The guard's one-line reason, without the SQL context lines that follow it."""
    return str(exc.orig).splitlines()[0]


def register_destination_refusal(app: FastAPI) -> None:
    @app.exception_handler(DBAPIError)
    async def _destination_refused(_request: Request, exc: DBAPIError) -> JSONResponse:
        if is_destination_refusal(exc):
            return JSONResponse(status_code=404, content={"detail": DESTINATION_REFUSED})
        if is_protected_input_refusal(exc):
            return JSONResponse(status_code=403, content={"detail": _refusal_reason(exc)})
        view = active_view_as()
        if view is not None and is_read_only_refusal(exc):
            return JSONResponse(status_code=403, content={"detail": read_only_detail(view)})
        raise exc
