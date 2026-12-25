"""Dramatiq actor that delivers audit events to configured HTTP destinations.

Called via `enqueue_delivery(event_id)` from `backend.core.ops.audit_log`
after an audit event is persisted. The actor loads the event row and
every enabled destination, formats the payload per destination's
``kind``, applies any ``event_filter`` prefix scoping, signs / auth-
headers per kind, and POSTs to the URL with a short timeout.
Outcome lands on the destination row (last_delivery_at /
last_delivery_status / last_error / last_delivery_http_code).

Retry policy: dramatiq's default exponential backoff. Fatal errors
(4xx responses, DNS failures) don't retry beyond dramatiq's max; they
just land in `last_error` on the destination row for the operator to
notice via the admin UI.
"""

from __future__ import annotations

import logging
import uuid
from datetime import datetime, timezone

import dramatiq
import httpx
from lodge_egress import EgressError, is_public_http_url
from lodge_egress import fetch as egress_fetch
from sqlmodel import Session

from backend.core.connectors.security.crypto import decrypt_string
from backend.core.enterprise_hooks import (
    audit_delivery_headers,
    audit_destinations_entitled,
    format_audit_delivery,
)
from backend.core.ops.audit_streaming import DELIVERY_TIMEOUT_SECONDS, enabled_destinations
from backend.models.audit.destinations import (
    AuditDestination,
    matches_filter,
)
from backend.models.audit.logs import AuditLog
from backend.modules.billing.plan_features import tenant_plan_includes
from backend.workers import runtime

logger = logging.getLogger(__name__)


def _get_engine():
    """Use the worker's budgeted process-local SQL engine."""
    return runtime.get_engine()


@dramatiq.actor(max_retries=5, min_backoff=1000, max_backoff=60_000)
def deliver_event(event_id: str) -> None:
    """Load an audit event and POST it to every enabled destination."""
    # Authoritative plan gate: destination rows left over from a plan
    # change (and messages queued before it) must not stream events out
    # of a Business deployment. The admin CRUD surface is 403-gated
    # separately.
    if not audit_destinations_entitled():
        return
    engine = _get_engine()
    with Session(engine) as session:
        try:
            event_uuid = uuid.UUID(event_id)
        except (ValueError, TypeError):
            logger.warning("Invalid audit event id for delivery: %r", event_id)
            return

        event = session.get(AuditLog, event_uuid)
        if event is None:
            logger.warning("Audit event %s not found for delivery", event_id)
            return

        destinations = (
            session.execute(
                enabled_destinations(event_tenant_id=event.tenant_id, filter_by_tenant=True)
            )
            .scalars()
            .all()
        )

        if not destinations:
            return

        # Destinations commit as they deliver, which expires loaded tenants,
        # so each tenant's plan is read once per event here.
        streams: dict[uuid.UUID | None, bool] = {}
        for dest in destinations:
            # Defense-in-depth tenant isolation: a destination may only receive
            # audit events from its own tenant (never cross-tenant or global
            # NULL-tenant events to a tenant webhook).
            if dest.tenant_id != event.tenant_id:
                continue
            # Per-destination event_filter scoping. Skip the
            # destination entirely (no body construction, no HTTP
            # call) when the event_type doesn't match the prefix
            # list. Saves a marshal+post round trip per filtered
            # event — meaningful when an operator scopes one SIEM
            # to security events only while another SIEM gets the
            # full firehose.
            if not matches_filter(event.event_type, dest.event_filter):
                continue
            # A downgraded self-serve organization keeps its destinations but
            # streams nothing until its plan includes audit streaming again.
            if dest.tenant_id not in streams:
                streams[dest.tenant_id] = tenant_plan_includes(
                    session, dest.tenant_id, "audit_streaming"
                )
            if not streams[dest.tenant_id]:
                continue

            try:
                body = format_audit_delivery(
                    dest.kind,
                    event_id=str(event.id),
                    event_type=event.event_type,
                    outcome=event.outcome,
                    created_at=(event.created_at.isoformat() if event.created_at else ""),
                    actor_user_id=(str(event.actor_user_id) if event.actor_user_id else None),
                    actor_email=event.actor_email,
                    target_type=event.target_type,
                    target_id=event.target_id,
                    ip_address=event.ip_address,
                    details=dict(event.details or {}),
                )
            except ValueError as exc:
                # Unhandled kind — record on the destination row so
                # the operator sees the misconfiguration without
                # combing worker logs.
                logger.error(
                    "audit destination %s has unhandled kind %r: %s",
                    dest.id,
                    dest.kind,
                    exc,
                )
                _record_failure(session, dest, str(exc))
                continue
            _deliver_to_destination(session, dest, body, event.event_type)


def _record_failure(session: Session, dest: AuditDestination, error: str) -> None:
    """Persist a delivery failure to the destination row without
    making any HTTP call. Used when the failure is detected
    pre-flight (decrypt failure, unhandled kind) so the operator
    still sees the cause in last_error.
    """
    dest.last_delivery_at = datetime.now(timezone.utc)
    dest.last_delivery_status = "failure"
    dest.last_delivery_http_code = None
    dest.last_error = error
    try:
        session.add(dest)
        session.commit()
    except Exception:
        logger.exception("Failed to record destination failure %s", dest.id)
        session.rollback()


#: Enough of a rejected delivery's response to diagnose it from the
#: destination row, without storing an arbitrarily large body.
_MAX_ERROR_BODY_BYTES = 2048


def _post(url: str, body: bytes, headers: dict[str, str]) -> tuple[int, str]:
    """POST ``body`` to a public host and return its status and response text.

    A tenant admin names the URL, and a failed delivery's response is shown
    back to them, so this goes through the egress guard: every address must
    be public, the connected peer is checked (no DNS rebinding), and a
    redirected POST is refused rather than replayed.
    """

    result = egress_fetch(
        url,
        authorizer=is_public_http_url,
        method="POST",
        body=body,
        headers=headers,
        allowed_methods=frozenset({"POST"}),
        timeout_seconds=DELIVERY_TIMEOUT_SECONDS,
        max_bytes=_MAX_ERROR_BODY_BYTES,
    )
    return result.status, result.body.decode("utf-8", errors="replace")


def _deliver_to_destination(
    session: Session,
    dest: AuditDestination,
    body: bytes,
    event_type: str,
) -> None:
    """POST one signed payload to a single destination and record the outcome.

    Swallows all exceptions — a failing destination must not block the
    others or crash the worker. Errors are recorded on the destination
    row for operator visibility.
    """
    # Optional Bearer-style auth header (Splunk HEC's
    # ``Authorization: Splunk <token>``, Datadog's ``DD-API-KEY``,
    # Elastic's ``Authorization: ApiKey ...``). Stored Fernet-
    # wrapped at rest; decrypted only at delivery time so the
    # decrypted plaintext lives in worker memory for the
    # duration of the POST and never lands in any audit row.
    decrypted_auth: str | None = None
    if dest.auth_header_name and dest.auth_header_value:
        try:
            decrypted_auth = decrypt_string(dest.auth_header_value)
        except Exception:  # noqa: BLE001 - decrypt of operator-stored secret
            # /security: do NOT POST unauthenticated to the
            # SIEM URL. Sending plaintext audit events to a
            # destination that's expecting auth would (a) leak
            # event metadata to a now-misconfigured endpoint and
            # (b) generate noise in the SIEM's reject queue. Skip
            # the delivery and record the cause so the operator
            # rotates the auth header.
            logger.warning(
                "Failed to decrypt auth header for destination %s; skipping delivery",
                dest.id,
            )
            _record_failure(
                session,
                dest,
                "auth header decrypt failed (rotate auth_header_value)",
            )
            return

    headers = audit_delivery_headers(
        kind=dest.kind,
        body=body,
        hmac_secret=dest.hmac_secret,
        auth_header_name=dest.auth_header_name,
        auth_header_value_decrypted=decrypted_auth,
        event_type=event_type,
    )

    now = datetime.now(timezone.utc)
    status_code: int | None = None
    error: str | None = None
    status: str

    try:
        status_code, text = _post(dest.url, body, headers)
        if 200 <= status_code < 300:
            status = "success"
        else:
            status = "failure"
            error = f"HTTP {status_code}: {text}"
    except EgressError:
        # The guard's message names the host; the type is enough to act on.
        status = "failure"
        error = "refused: the destination is not a public address, or it redirected"
    except httpx.TimeoutException:
        status = "failure"
        error = f"timeout after {DELIVERY_TIMEOUT_SECONDS}s"
    except httpx.RequestError as exc:
        # /security: only the exception type, never str(exc), to
        # avoid leaking destination URLs / tokens that surface in
        # connection-error messages from httpx.
        status = "failure"
        error = type(exc).__name__
    except Exception as exc:
        status = "failure"
        error = f"unexpected: {type(exc).__name__}"
        logger.exception("Unexpected error delivering audit event to %s", dest.url)

    dest.last_delivery_at = now
    dest.last_delivery_status = status
    dest.last_delivery_http_code = status_code
    dest.last_error = error
    try:
        session.add(dest)
        session.commit()
    except Exception:
        logger.exception("Failed to update audit destination %s after delivery", dest.id)
        session.rollback()
