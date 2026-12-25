"""Report server failures to PostHog: 5xx responses and failed worker jobs.

The API middleware records the route template (``/api/projects/{project_id}``),
never the concrete path, so ids, search terms and capability tokens in URLs
stay out. Unhandled exceptions also go to PostHog error tracking with their
type and stack, and without their message (see ``properties``).
"""

from __future__ import annotations

import uuid
from typing import Any

import dramatiq
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from backend.core.middleware.tenant_context import REQUEST_TENANT_STATE_ATTR
from backend.modules.analytics import client, events

_UNMATCHED_ROUTE = "/unmatched"


def _route_template(scope: Scope) -> str:
    route = scope.get("route")
    path = getattr(route, "path", None)
    return path if isinstance(path, str) and path.startswith("/") else _UNMATCHED_ROUTE


def _request_tenant(scope: Scope) -> uuid.UUID | None:
    value = (scope.get("state") or {}).get(REQUEST_TENANT_STATE_ATTR)
    return value if isinstance(value, uuid.UUID) else None


class AnalyticsErrorMiddleware:
    """Send ``api_error`` for every 5xx and error tracking for unhandled exceptions."""

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http" or not client.is_active():
            await self.app(scope, receive, send)
            return
        status_code = 0

        async def observe(message: Message) -> None:
            nonlocal status_code
            if message["type"] == "http.response.start":
                status_code = int(message["status"])
            await send(message)

        try:
            await self.app(scope, receive, observe)
        except Exception as exc:
            self._report(scope, status_code or 500, exc)
            raise
        if status_code >= 500:
            self._report(scope, status_code, None)

    @staticmethod
    def _report(scope: Scope, status_code: int, exc: BaseException | None) -> None:
        tenant_id = _request_tenant(scope)
        route = _route_template(scope)
        method = str(scope.get("method", "")).lower() or "unknown"
        events.api_error(
            tenant_id=tenant_id,
            user_id=None,
            method=method,
            route=route,
            status_code=status_code,
            exception_type=type(exc).__name__ if exc is not None else None,
        )
        if exc is not None:
            client.capture_exception(
                exc,
                tenant_id=tenant_id,
                properties={"route": route, "method": method, "status_code": status_code},
            )


def _message_tenant(message: Any) -> uuid.UUID | None:
    raw = message.options.get("tenant_id")
    try:
        return uuid.UUID(str(raw)) if raw is not None else None
    except (TypeError, ValueError):
        return None


class AnalyticsWorkerMiddleware(dramatiq.Middleware):
    """Send ``job_failed`` for each failed attempt and flush before exit.

    Register it ``before=Retries``: after-hooks run in reverse order, so this
    one then sees the attempt count Retries just incremented and whether
    Retries gave up (``message.failed``).
    """

    def after_process_message(  # type: ignore[no-untyped-def]
        self, broker, message, *, result=None, exception=None
    ):
        if exception is None or not client.is_active():
            return
        attempt = int(message.options.get("retries", 0) or 0)
        tenant_id = _message_tenant(message)
        events.job_failed(
            tenant_id=tenant_id,
            job_type=message.actor_name,
            exception_type=type(exception).__name__,
            attempt=attempt,
            will_retry=not message.failed,
        )
        client.capture_exception(
            exception,
            tenant_id=tenant_id,
            properties={"job_type": message.actor_name, "attempt": attempt},
        )

    def before_worker_shutdown(self, broker, worker):  # type: ignore[no-untyped-def]
        client.flush()


__all__ = ["AnalyticsErrorMiddleware", "AnalyticsWorkerMiddleware"]
