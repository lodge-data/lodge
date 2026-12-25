"""Structured failure contract shared by every model lifecycle route."""

from __future__ import annotations

import logging
from typing import Any, Callable, Coroutine

from fastapi import Request, Response, status
from fastapi.responses import JSONResponse
from fastapi.routing import APIRoute

logger = logging.getLogger(__name__)


class ModelingRoute(APIRoute):
    """Return a structured 500 for a failure no route anticipated.

    Exceptions the application already renders (``HTTPException``, request
    validation, spend refusals, and any other registered handler) pass through
    unchanged. Anything else is logged with its traceback and answered with the
    ``{code, message}`` detail every modeling error uses, instead of a bare
    "Internal Server Error" that tells the client nothing.
    """

    def get_route_handler(self) -> Callable[[Request], Coroutine[Any, Any, Response]]:
        handler = super().get_route_handler()

        async def route(request: Request) -> Response:
            try:
                return await handler(request)
            except Exception as exc:
                handlers = request.app.exception_handlers
                if any(cls in handlers for cls in type(exc).__mro__ if cls is not Exception):
                    raise
                logger.exception("Model request %s %s failed", request.method, request.url.path)
                return JSONResponse(
                    status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                    content={
                        "detail": {
                            "code": "model_request_failed",
                            "message": "The model request failed unexpectedly",
                        }
                    },
                )

        return route
