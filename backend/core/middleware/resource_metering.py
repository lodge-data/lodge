"""Admit authenticated requests and settle complete streamed transfers."""

from __future__ import annotations

import asyncio
import logging
import re
import uuid
from collections.abc import Callable, Sequence

from fastapi import HTTPException
from sqlalchemy import text
from sqlalchemy.exc import OperationalError
from sqlalchemy.exc import TimeoutError as PoolTimeoutError
from starlette.requests import Request
from starlette.responses import JSONResponse
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from backend.core.auth.realtime_service import realtime_service_authenticated
from backend.core.db.session import get_control_session
from backend.core.middleware.tenant_context import get_request_tenant_id
from backend.modules.metering.admission import AdmissionRefused, settle_many
from backend.modules.metering.policy import HARD_PLAN_LIMITS, ResourcePolicy
from backend.modules.metering.request_admission import (
    Admitted,
    ConcurrencyLanes,
    admission,
)
from backend.modules.metering.request_lease import detach_lease, open_lease, settle_lease
from backend.modules.metering.resources import admit_resources
from backend.modules.metering.write_gate import (
    BILLING_BLOCKS,
    BILLING_REFUSALS,
    billing_refusal,
    hard_limit_refusal,
)

logger = logging.getLogger(__name__)

# A request refused for concurrency is refused because other requests of the
# same tenant are still running. They finish in well under a second for the
# reads an app makes, so one second is when a retry is likely to be admitted.
CONCURRENCY_RETRY_AFTER_SECONDS = "1"
# Admission could not run at all (pool or lock wait): the work was never
# started, so the caller may retry the identical request.
ADMISSION_BUSY_RETRY_AFTER_SECONDS = "1"


#: Reads stay open to a read-only tenant, and so does everything it needs to
#: get writable again or leave: signing in, billing, AI and tenant settings,
#: and exports. A realtime session decides by its own mode (read or write).
_READ_METHODS = frozenset({"GET", "HEAD", "OPTIONS"})
_BILLING_OPEN_PATH = re.compile(
    r"/api/(?:auth/.*|billing/.*|realtime/sessions"
    r"|admin/tenant-config(?:/.*)?|admin/ai-setup(?:/.*)?"
    r"|admin/tenants/[0-9a-fA-F-]{36}/(?:settings|ai-funding|config(?:/.*)?)"
    r"|.*/export)"
)


def billing_gated(method: str, path: str) -> bool:
    """Whether a read-only (unpaid or capped) tenant is refused this request."""
    return method not in _READ_METHODS and not _BILLING_OPEN_PATH.fullmatch(path)


def _refusal(exc: AdmissionRefused) -> HTTPException:
    """The 429 for a refused admission.

    A concurrency refusal clears as soon as the tenant's other requests
    finish, so it says so and carries ``Retry-After``. An exhausted allowance
    clears only when its period rolls over, so it names the administrator and
    carries no retry hint a client would hammer. A read-only tenant's write
    is a 402 naming the billing page, and so is a Free (or Growth trial)
    organization's work past one of its hard allowances, which also names the
    resource.
    """
    if exc.reason in BILLING_REFUSALS:
        return billing_refusal(exc.reason)
    if exc.reason in HARD_PLAN_LIMITS:
        return hard_limit_refusal(exc.reason, exc.metric)
    if exc.reason == "concurrency_exhausted":
        return HTTPException(
            status_code=429,
            detail={
                "code": exc.reason,
                "metric": exc.metric,
                "message": "This organization has too many requests in flight. Retry shortly.",
            },
            headers={"Retry-After": CONCURRENCY_RETRY_AFTER_SECONDS},
        )
    return HTTPException(
        status_code=429,
        detail={
            "code": exc.reason,
            "metric": exc.metric,
            "message": "This organization cannot start another request. Contact an administrator.",
        },
    )


def _public_refusal(exc: AdmissionRefused) -> HTTPException:
    """The 429 for a refused public-app request, in the same contract as ``_refusal``.

    A visitor cannot act on "contact an administrator", so both causes say only
    that the app is busy; only a concurrency refusal carries ``Retry-After``.
    A write to a read-only tenant's app is a 402 that names no billing detail.
    """
    if exc.reason in BILLING_BLOCKS:
        return HTTPException(
            status_code=402,
            detail={"code": exc.reason, "message": "This app is read-only right now."},
        )
    if exc.reason == "concurrency_exhausted":
        return HTTPException(
            status_code=429,
            detail={
                "code": exc.reason,
                "metric": exc.metric,
                "message": "This app has too many requests in flight. Retry shortly.",
            },
            headers={"Retry-After": CONCURRENCY_RETRY_AFTER_SECONDS},
        )
    return HTTPException(
        status_code=429,
        detail={
            "code": exc.reason,
            "metric": exc.metric,
            "message": "This app cannot serve more requests right now.",
        },
    )


def api_key_lanes(key_id: uuid.UUID, key_limit: int | None) -> ConcurrencyLanes:
    """An API key's own in-flight lane: its configured ceiling, else its plan's.

    The plan's per-key ceiling falls back to the tenant's request ceiling, so a
    tenant without a per-key setting gives each key the size it always had,
    from a pool no longer shared with the tenant's people.
    """

    def lanes(policy: ResourcePolicy | None) -> list[tuple[str, int | None]]:
        limit = key_limit
        if limit is None and policy is not None:
            limit = policy.max_concurrent_requests_per_api_key
            if limit is None:
                limit = policy.max_concurrent_requests
        # A lane with no limit takes no slot (``_concurrency_scopes``).
        return [(f"key:{key_id}", limit)]

    return lanes


def _remember_admission(request: Request, admitted: Admitted | None, flag: str) -> None:
    if admitted is not None:
        request.state.request_admissions = [
            *getattr(request.state, "request_admissions", []),
            admitted,
        ]
    setattr(request.state, flag, True)


async def admit_public_request(
    request: Request,
    *,
    tenant_id: uuid.UUID | None,
    scopes: Sequence[tuple[str, int]],
) -> None:
    """Admit an anonymous public-app request in its own lane.

    The slots come from ``scopes`` (the publication, the visitor, the address),
    never from the owner tenant's ``max_concurrent_requests``; the request still
    counts against the tenant's allowances. A publication without a tenant has
    no allowances of its own and takes only its slots.
    """
    flag = "resource_admitted"
    if getattr(request.state, flag, False):
        return
    try:
        if tenant_id is None:
            admitted: Admitted | None = await admission.hold(scopes)
        else:
            admitted = await admission.admit(
                tenant_id,
                enforce=True,
                factory=lambda: get_control_session(),
                reserve_exact=_exact_reservation(tenant_id, enforce=True),
                lanes=lambda _policy: scopes,
                writes=request.method not in _READ_METHODS,
            )
    except AdmissionRefused as exc:
        raise _public_refusal(exc) from exc
    except (PoolTimeoutError, OperationalError) as exc:
        raise _admission_busy(exc) from exc
    _remember_admission(request, admitted, flag)


def _admission_busy(exc: Exception) -> HTTPException:
    # The control pool or the admission lock was busy. Nothing ran, and a
    # bare 500 gives a client no way to know a retry is safe.
    logger.warning("Request admission unavailable: %s", type(exc).__name__)
    return HTTPException(
        status_code=503,
        detail="Request admission is busy. Retry shortly.",
        headers={"Retry-After": ADMISSION_BUSY_RETRY_AFTER_SECONDS},
    )


def _exact_reservation(
    tenant_id: uuid.UUID | None, *, enforce: bool
) -> Callable[[], list[tuple[uuid.UUID, str, uuid.UUID | None]]]:
    def reserve_exact() -> list[tuple[uuid.UUID, str, uuid.UUID | None]]:
        # Only reached inside an allowance's margin, where the limit itself must
        # be enforced exactly (see ``request_usage``).
        with get_control_session() as session:
            # Admission must never turn one stalled request into a process-wide
            # database pool outage. PostgreSQL releases the transaction-scoped
            # advisory lock if this tiny transaction stops making progress,
            # while contenders fail quickly instead of filling every API pool.
            session.execute(text("SET LOCAL lock_timeout = '5s'"))
            session.execute(text("SET LOCAL idle_in_transaction_session_timeout = '15s'"))
            rows = admit_resources(
                session,
                tenant_id=tenant_id,
                # A request header can name a project before route-level
                # authorization verifies it. Only attribute this meter to
                # the authenticated tenant at this boundary.
                project_id=None,
                quantities={"api_calls": 1, "egress_bytes": 0},
                operation_id=uuid.uuid4(),
                kind="request",
                enforce=enforce,
                # The in-flight ceiling is enforced by ``admission`` already.
                check_concurrency=False,
            )
            result = [(row.id, row.metric, row.tenant_id) for row in rows]
            session.commit()
            return result

    return reserve_exact


async def admit_request(
    request: Request,
    *,
    deployment: bool = False,
    lanes: ConcurrencyLanes | None = None,
) -> None:
    """Called after authentication, once even when several dependencies resolve it.

    ``lanes`` names the request's own in-flight scopes (an API key's); without
    them the request takes a slot of its tenant's ``max_concurrent_requests``.
    """
    if request.url.path == "/api/internal/realtime/resources" and realtime_service_authenticated(
        request
    ):
        return
    tenant_id = None if deployment else get_request_tenant_id(request)
    flag = "resource_deployment_admitted" if deployment else "resource_admitted"
    if not deployment and tenant_id is None:
        return
    if getattr(request.state, flag, False):
        return
    # Keep recovery and capacity administration available after exhaustion.
    path = request.url.path
    recovery = path.startswith("/api/auth/") or path in {
        "/api/admin/config",
        "/health",
        "/healthz",
        "/healthz/live",
        "/healthz/ready",
        "/api/health",
        "/metrics",
    }
    if request.method == "GET" and path in {
        "/api/admin/tenants",
        "/api/admin/models",
        "/api/admin/entitlements",
    }:
        recovery = True
    if request.method in {"GET", "PUT", "PATCH"} and re.fullmatch(
        r"/api/admin/(?:tenants/[0-9a-fA-F-]{36}/(?:settings|config(?:/[^/]+)?)"
        r"|tenant-config(?:/[^/]+)?|tenant-usage/[0-9a-fA-F-]{36})",
        path,
    ):
        recovery = True
    enforce = request.method not in {"DELETE", "OPTIONS"} and not recovery
    try:
        admitted = await admission.admit(
            tenant_id,
            enforce=enforce,
            factory=lambda: get_control_session(),
            reserve_exact=_exact_reservation(tenant_id, enforce=enforce),
            lanes=None if deployment else lanes,
            writes=not deployment and billing_gated(request.method, path),
        )
    except AdmissionRefused as exc:
        raise _refusal(exc) from exc
    except (PoolTimeoutError, OperationalError) as exc:
        raise _admission_busy(exc) from exc
    _remember_admission(request, admitted, flag)


class ResourceMeteringMiddleware:
    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] == "lifespan":
            await self.app(scope, _flush_on_shutdown(receive), send)
            return
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        try:
            await admit_request(Request(scope, receive), deployment=True)
        except HTTPException as exc:
            await JSONResponse(
                status_code=exc.status_code,
                content={"detail": exc.detail},
                headers=exc.headers,
            )(scope, receive, send)
            return
        sent_bytes = 0
        failed = True
        lease_token = open_lease()

        async def measured_send(message: Message) -> None:
            nonlocal sent_bytes
            await send(message)
            if message["type"] == "http.response.body":
                sent_bytes += len(message.get("body", b""))

        try:
            await self.app(scope, receive, measured_send)
            failed = False
        finally:
            lease = detach_lease(lease_token)
            state = scope.get("state", {})
            admitted = state.get("request_admissions", [])
            reservations = [row for item in admitted for row in item.reservations]
            if reservations or (lease is not None and lease.pending()):
                # One shielded thread and one transaction settle the request and
                # the storage operations it leased, so a cancellation cannot
                # stop between the two.
                def finish() -> None:
                    with get_control_session() as session:
                        settle_lease(lease, session)
                        settle_many(
                            session,
                            [
                                (
                                    admission_id,
                                    tenant_id,
                                    1 if metric == "api_calls" else sent_bytes,
                                )
                                for admission_id, metric, tenant_id in reservations
                            ],
                            failed=failed,
                        )
                        session.commit()

                try:
                    await asyncio.shield(asyncio.to_thread(finish))
                except Exception:
                    logger.exception(
                        "Request resource settlement failed; "
                        "reservations=%s sent_bytes=%s failed=%s",
                        reservations,
                        sent_bytes,
                        failed,
                    )
            if admitted:
                # Counts the bytes sent and frees the in-flight slots; a slot that
                # cannot be freed here expires on its own.
                try:
                    await asyncio.shield(admission.finish(admitted, sent_bytes))
                except Exception:
                    logger.exception("Request slot release failed; the lease will expire")


def _flush_on_shutdown(receive: Receive) -> Receive:
    """Write counted request usage before the application closes its database."""

    async def wrapped() -> Message:
        message = await receive()
        if message["type"] == "lifespan.shutdown":
            await admission.shutdown()
        return message

    return wrapped
