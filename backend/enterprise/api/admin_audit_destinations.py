"""Admin CRUD for external audit event streaming destinations."""

from __future__ import annotations

import logging
import uuid
from datetime import datetime, timezone
from typing import TYPE_CHECKING, cast

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel

if TYPE_CHECKING:
    from sqlmodel import Session

from backend.api.auth.tenant_capabilities import require_tenant_capability
from backend.api.deps import get_session
from backend.core.auth.base import AuthUser
from backend.core.connectors.security.crypto import encrypt_string
from backend.core.enterprise_hooks import (
    require_audit_destinations_entitlement,
    require_plan_feature,
)
from backend.core.middleware.tenant_context import get_tenant_id
from backend.enterprise.audit.siem import format_for_kind
from backend.models.audit.destinations import (
    ALL_KINDS,
    AuditDestination,
    AuditDestinationCreate,
    AuditDestinationRead,
    AuditDestinationUpdate,
    mask_secret,
)

logger = logging.getLogger(__name__)

# The plan gate is a router-level dependency so every route (including
# ones added later) refuses on a Business deployment.
router = APIRouter(
    prefix="/admin/audit-destinations",
    tags=["admin", "audit-destinations"],
    dependencies=[
        Depends(require_audit_destinations_entitlement),
        Depends(require_plan_feature("audit_streaming")),
    ],
)


def _get_destination_for_admin(
    session: "Session",
    admin: AuthUser,
    destination_id: uuid.UUID,
) -> AuditDestination:
    """Tenant-scoped variant of get_or_404 for AuditDestination.

    /security M10: a tenant-admin must NOT be able to read,
    update, delete, or test-fire a destination owned by a
    different tenant. The 404 anti-enumeration shape applies —
    cross-tenant probes look identical to "doesn't exist."
    Sysadmins (admin.tenant_id is None) bypass the scope for
    cross-tenant ops.

    Deployment-level (NULL-tenant) destinations are listed to tenant
    admins read-only, so they are visible but not theirs to change:
    modifying, deleting, or test-firing one (which would send the
    deployment's HMAC secret and auth header to its URL) is refused with
    403 and a clear message rather than the 404 used for other tenants'
    rows, because the row is shown in the tenant admin's own list.
    """
    dest = session.get(AuditDestination, destination_id)
    if dest is None:
        raise HTTPException(status_code=404, detail="Destination not found")
    caller_tenant = get_tenant_id() or admin.tenant_id
    if caller_tenant is not None:
        if dest.tenant_id is None:
            raise HTTPException(
                status_code=403,
                detail=(
                    "Deployment-level destinations can only be changed by a system administrator"
                ),
            )
        if dest.tenant_id != caller_tenant:
            # Anti-enumeration: same 404 as missing-row.
            raise HTTPException(status_code=404, detail="Destination not found")
    return dest


def _to_read(dest: AuditDestination) -> AuditDestinationRead:
    return AuditDestinationRead(
        id=dest.id,
        created_at=dest.created_at,
        tenant_id=dest.tenant_id,
        name=dest.name,
        url=dest.url,
        hmac_secret_hint=mask_secret(dest.hmac_secret),
        enabled=dest.enabled,
        kind=dest.kind,
        event_filter=dest.event_filter,
        auth_header_name=dest.auth_header_name,
        # Boolean projection only — never the encrypted blob, never
        # the decrypted plaintext. The HEC token is one-way at the
        # admin surface (set or rotate, never read back).
        auth_header_set=bool(dest.auth_header_value),
        last_delivery_at=dest.last_delivery_at,
        last_delivery_status=dest.last_delivery_status,
        last_delivery_http_code=dest.last_delivery_http_code,
        last_error=dest.last_error,
    )


def _validate_destination_input(
    *,
    url: str | None,
    hmac_secret: str | None,
    kind: str | None,
    event_filter: list[str] | None,
    auth_header_name: str | None,
    auth_header_value: str | None = None,
) -> None:
    """Shared validation across create + update. Raises HTTPException
    with operator-readable messages on each failure."""
    if url is not None and not url.startswith(("http://", "https://")):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="url must start with http:// or https://",
        )
    if hmac_secret is not None and len(hmac_secret) < 16:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="hmac_secret must be at least 16 characters",
        )
    if kind is not None and kind not in ALL_KINDS:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"kind must be one of {sorted(ALL_KINDS)}",
        )
    if event_filter is not None:
        if not isinstance(event_filter, list):
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="event_filter must be a list of strings",
            )
        for entry in event_filter:
            if not isinstance(entry, str) or not entry:
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail="event_filter entries must be non-empty strings",
                )
    if auth_header_name is not None:
        # Header names are case-insensitive but we store as-given.
        # Restrict to ASCII letter/digit/hyphen/underscore — Python's
        # ``str.isalnum()`` accepts all Unicode letters including
        # full-width / lookalike characters that httpx will refuse
        # to encode at delivery time, producing silent infinite
        # failures. ASCII-only keeps the validation in lockstep with
        # the wire encoding.
        if not auth_header_name or not all(
            c.isascii() and (c.isalnum() or c in "-_") for c in auth_header_name
        ):
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=(
                    "auth_header_name must be non-empty ASCII alphanumeric, "
                    "hyphen, or underscore characters"
                ),
            )
    if auth_header_value is not None and ("\r" in auth_header_value or "\n" in auth_header_value):
        # /security: CRLF in a header value is the classic header-
        # injection attack vector. httpx rejects it but the
        # defensive check belongs here so a future swap to a more
        # permissive HTTP client doesn't open the door.
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="auth_header_value must not contain CR or LF",
        )


@router.get("", response_model=list[AuditDestinationRead])
def list_destinations(
    admin: AuthUser = Depends(require_tenant_capability("security.audit.read")),
) -> list[AuditDestinationRead]:
    """List configured audit event destinations.

    /security M10: tenant-scoped. A tenant admin sees only their
    own tenant's destinations. Sysadmins (admin.tenant_id is None)
    see every destination across the deployment for cross-tenant
    oversight. Without this filter, a tenant-A admin could read
    tenant-B's destination URLs, kinds, and last-error fields —
    a cross-tenant metadata leak.
    """
    from sqlalchemy import select as sa_select

    with get_session() as session:
        stmt = sa_select(AuditDestination).order_by(AuditDestination.name)
        if admin.tenant_id is not None:
            # Tenant admin: scope to own tenant. Legacy
            # NULL-tenant rows remain visible (matches the rest of
            # the admin surface; see
            # backend.core.auth.project_access.tenant_mismatch).
            from sqlalchemy import or_
            from sqlmodel import col

            stmt = stmt.where(
                or_(
                    AuditDestination.tenant_id == admin.tenant_id,  # type: ignore[arg-type]
                    col(AuditDestination.tenant_id).is_(None),
                )
            )
        rows = session.execute(stmt).scalars().all()
        return [_to_read(d) for d in rows]


@router.post(
    "",
    response_model=AuditDestinationRead,
    status_code=status.HTTP_201_CREATED,
)
def create_destination(
    body: AuditDestinationCreate,
    _admin: AuthUser = Depends(require_tenant_capability("security.audit.manage")),
) -> AuditDestinationRead:
    """Create a new HTTP webhook destination.

    The HMAC secret and the auth_header_value are stored server-side
    encrypted and never echoed back on subsequent reads — only a masked
    hint (last 4 chars of the HMAC) and a boolean (auth_header_set).
    """
    _validate_destination_input(
        url=body.url,
        hmac_secret=body.hmac_secret,
        kind=body.kind,
        event_filter=body.event_filter,
        auth_header_name=body.auth_header_name,
        auth_header_value=body.auth_header_value,
    )

    # Fernet-wrap the auth header value at write so the row
    # carries ciphertext only. Decryption happens lazily in the
    # delivery worker with the value living in process memory only
    # for the duration of the POST.
    encrypted_auth: str | None = None
    if body.auth_header_value:
        encrypted_auth = encrypt_string(body.auth_header_value)

    with get_session() as session:
        dest = AuditDestination(
            name=body.name,
            url=body.url,
            hmac_secret=body.hmac_secret,
            enabled=body.enabled,
            kind=body.kind,
            event_filter=body.event_filter,
            auth_header_name=body.auth_header_name,
            auth_header_value=encrypted_auth,
        )
        session.add(dest)
        session.commit()
        session.refresh(dest)
        return _to_read(dest)


@router.patch("/{destination_id}", response_model=AuditDestinationRead)
def update_destination(
    destination_id: uuid.UUID,
    body: AuditDestinationUpdate,
    admin: AuthUser = Depends(require_tenant_capability("security.audit.manage")),
) -> AuditDestinationRead:
    """Update a destination's fields. Omitted fields are left alone."""
    fields_set = getattr(body, "model_fields_set", None)
    if fields_set is None:
        fields_set = getattr(body, "__fields_set__", set())
    fields_set = cast(set[str], fields_set)
    _validate_destination_input(
        url=body.url,
        hmac_secret=body.hmac_secret,
        kind=body.kind,
        event_filter=body.event_filter,
        auth_header_name=body.auth_header_name,
        auth_header_value=body.auth_header_value,
    )
    with get_session() as session:
        dest = _get_destination_for_admin(session, admin, destination_id)
        if body.name is not None:
            dest.name = body.name
        if body.url is not None:
            dest.url = body.url
        if body.hmac_secret is not None:
            dest.hmac_secret = body.hmac_secret
        if body.enabled is not None:
            dest.enabled = body.enabled
        if body.kind is not None:
            dest.kind = body.kind
        if "event_filter" in fields_set:
            # Pass-through. Distinct semantics:
            #   absent    → leave alone
            #   None      → firehose / deliver every audit event
            #   []        → operator-paused (deliver nothing)
            #   [prefix*] → scoped delivery
            # See matches_filter() docstring.
            dest.event_filter = body.event_filter
        if "auth_header_name" in fields_set:
            dest.auth_header_name = body.auth_header_name or None
        if body.auth_header_value is not None:
            # Empty string clears the auth header entirely (rotation
            # back to no-auth). Otherwise re-wrap with the current
            # secret-encryption key.
            dest.auth_header_value = (
                encrypt_string(body.auth_header_value) if body.auth_header_value else None
            )
        session.add(dest)
        session.commit()
        session.refresh(dest)
        return _to_read(dest)


@router.delete("/{destination_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_destination(
    destination_id: uuid.UUID,
    admin: AuthUser = Depends(require_tenant_capability("security.audit.manage")),
) -> None:
    """Delete a destination. No confirmation; destructive.
    Tenant-scoped — see _get_destination_for_admin docstring.
    """
    with get_session() as session:
        dest = _get_destination_for_admin(session, admin, destination_id)
        session.delete(dest)
        session.commit()


# The test delivery shows the operator at most 500 characters of an error
# body, so 1 MiB is ample, and it stops a compressed bomb from a hostile
# destination from decoding into gigabytes inside the admin request.
TEST_DELIVERY_ERROR_BODY_MAX_BYTES = 1024 * 1024


class TestDeliveryResponse(BaseModel):
    ok: bool
    http_status: int | None = None
    error: str | None = None


@router.post("/{destination_id}/test", response_model=TestDeliveryResponse)
def test_destination(
    destination_id: uuid.UUID,
    admin: AuthUser = Depends(require_tenant_capability("security.audit.manage")),
) -> TestDeliveryResponse:
    """Send a synthetic signed payload to verify connectivity and signing.

    Runs synchronously in the admin request so the operator sees the
    result immediately. The payload has event_type="test.delivery" so
    receivers can route it away from real audit event handlers.
    """
    import httpx

    from backend.core.connectors.security.crypto import decrypt_string
    from backend.core.io.http_body import bounded_error_text, bounded_request_headers
    from backend.core.ops.audit_streaming import DELIVERY_TIMEOUT_SECONDS
    from backend.enterprise.audit.siem import build_delivery_headers

    with get_session() as session:
        dest = _get_destination_for_admin(session, admin, destination_id)

        body = format_for_kind(
            dest.kind,
            event_id=str(uuid.uuid4()),
            event_type="test.delivery",
            outcome="success",
            created_at=datetime.now(timezone.utc).isoformat(),
            actor_user_id=None,
            actor_email="test-delivery",
            target_type=None,
            target_id=None,
            ip_address=None,
            details={"note": "Synthetic test payload from admin UI"},
        )
        decrypted_auth: str | None = None
        if dest.auth_header_name and dest.auth_header_value:
            try:
                decrypted_auth = decrypt_string(dest.auth_header_value)
            except Exception:  # noqa: BLE001 - operator-stored secret
                return TestDeliveryResponse(
                    ok=False,
                    http_status=None,
                    error=(
                        "Failed to decrypt auth header. The destination "
                        "was likely created under a different "
                        "LODGE_SECRET_KEY; rotate the auth header value."
                    ),
                )
        headers = build_delivery_headers(
            kind=dest.kind,
            body=body,
            hmac_secret=dest.hmac_secret,
            auth_header_name=dest.auth_header_name,
            auth_header_value_decrypted=decrypted_auth,
            event_type="test.delivery",
        )

        try:
            with httpx.Client(timeout=DELIVERY_TIMEOUT_SECONDS) as client:
                with client.stream(
                    "POST", dest.url, content=body, headers=bounded_request_headers(headers)
                ) as response:
                    ok = 200 <= response.status_code < 300
                    return TestDeliveryResponse(
                        ok=ok,
                        http_status=response.status_code,
                        error=None
                        if ok
                        else bounded_error_text(
                            response, TEST_DELIVERY_ERROR_BODY_MAX_BYTES, sender="destination"
                        )[:500],
                    )
        except httpx.TimeoutException:
            return TestDeliveryResponse(
                ok=False,
                http_status=None,
                error=f"timeout after {DELIVERY_TIMEOUT_SECONDS}s",
            )
        except httpx.RequestError as exc:
            # /security: type-name only, no str(exc) — connection
            # error messages can carry the destination URL or
            # token fragments.
            return TestDeliveryResponse(
                ok=False,
                http_status=None,
                error=type(exc).__name__,
            )
