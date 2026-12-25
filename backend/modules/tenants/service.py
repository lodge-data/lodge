"""Tenant service layer.

CRUD + state-machine helpers around :class:`Tenant`. Caller
owns transactions; helpers flush but do NOT commit so the
caller can compose them with surrounding work atomically.

State machine (enforced here, validated at the DB CHECK
layer):

    active   <-> suspended       — admin flip in either direction.
    active | suspended -> deleted — terminal soft-delete.
    deleted -> *                 — REJECTED. Recovery requires a new tenant.

Soft-delete semantics: deleting stamps ``deleted_at = utcnow()``
and ``status = 'deleted'``. The partial unique indexes in 0095
on ``(name) WHERE deleted_at IS NULL`` and ``(slug) WHERE
deleted_at IS NULL`` then release the deleted row's identifiers
back to the namespace, so a typo on creation doesn't poison
those names forever.

Domain events: every state-changing call emits a
``tenant.{verb}`` event. ``actor_id`` is left to the API layer
to populate (the helper isn't aware of the HTTP-level user
identity).
"""

from __future__ import annotations

import logging
import uuid
from typing import Any, Optional

from pydantic import ValidationError
from sqlalchemy.exc import IntegrityError
from sqlmodel import Session, col, select

from backend.models.base import utcnow
from backend.models.tenants.tenants import Tenant
from backend.modules.events.bus import build_domain_event, publish_and_persist
from backend.modules.metering.policy import refuse_unenforceable_realtime_limits
from backend.modules.tenants.limits import ensure_deployment_tenant_capacity
from backend.modules.tenants.settings import (
    TenantSettings,
    serialize_settings,
    stored_resource_policy,
)

logger = logging.getLogger(__name__)


# Status-transition guard. Mirrors the table-level CHECK plus
# adds the directional rule that ``deleted`` is terminal.
_ALLOWED_TRANSITIONS: dict[str, frozenset[str]] = {
    "active": frozenset({"suspended", "deleted"}),
    "suspended": frozenset({"active", "deleted"}),
    "deleted": frozenset(),  # terminal
}


class TenantError(Exception):
    """Base for tenant-service errors. Distinct exception tree
    so callers can catch tenant-specific failures without
    swallowing generic ValueError / IntegrityError from
    elsewhere."""


class DuplicateTenantError(TenantError):
    """Raised when create_tenant collides with an existing
    active or suspended tenant on (name) or (slug)."""


class TenantNotFoundError(TenantError):
    """Raised when an operation targets a tenant id that
    doesn't exist or is soft-deleted (depending on the
    helper's semantics)."""


class IllegalTenantTransitionError(TenantError):
    """Raised when set_tenant_status is asked to flip into a
    state the state machine doesn't permit (e.g. deleted ->
    anything)."""


class InvalidTenantSettingsError(TenantError):
    """Raised when a settings dict fails TenantSettings validation.
    Wraps pydantic ValidationError so callers can catch a typed
    tenant error without depending on pydantic internals."""

    def __init__(self, message: str, validation_error: ValidationError):
        super().__init__(message)
        self.validation_error = validation_error


def validate_settings_dict(raw: dict[str, Any]) -> dict[str, Any]:
    """Coerce a free-form settings dict through TenantSettings to
    catch unknown keys / type mismatches BEFORE the row hits the
    DB. Returns the canonicalized dict (empty / default fields
    dropped) so the on-disk JSONB stays compact.

    Empty dict is a no-op (TenantSettings has all-optional fields,
    so ``{}`` always validates and round-trips to ``{}``).
    """
    try:
        validated = TenantSettings.model_validate(raw)
    except ValidationError as exc:
        # The wrapping exception keeps the typed tree clean while
        # preserving the pydantic detail (callers / API layer can
        # surface ``exc.validation_error.errors()`` to the user).
        raise InvalidTenantSettingsError(
            "Tenant settings failed validation; see .validation_error",
            exc,
        ) from exc
    return serialize_settings(validated)


def _publish(
    session: Session,
    *,
    verb: str,
    tenant: Tenant,
    actor_id: Optional[uuid.UUID] = None,
    extra_payload: Optional[dict[str, Any]] = None,
) -> None:
    """Helper for the four tenant.* events emitted by this
    module. Keeps the payload shape consistent across callers."""
    payload: dict[str, Any] = {
        "tenant_id": str(tenant.id),
        "name": tenant.name,
        "slug": tenant.slug,
        "status": tenant.status,
    }
    if extra_payload:
        payload.update(extra_payload)
    publish_and_persist(
        session,
        build_domain_event(
            verb=verb,
            actor_id=actor_id,
            payload=payload,
        ),
    )


def create_tenant(
    session: Session,
    *,
    name: str,
    slug: str,
    display_name: Optional[str] = None,
    settings: Optional[dict[str, Any]] = None,
    actor_id: Optional[uuid.UUID] = None,
) -> Tenant:
    """Provision a new tenant. Caller owns the transaction;
    this helper flushes (so an IntegrityError surfaces here)
    but does NOT commit.

    Raises :class:`DuplicateTenantError` if (name) or (slug)
    already exist on a non-deleted tenant. The partial unique
    index in 0095 catches the conflict; we surface a typed
    error rather than letting psycopg2's raw text bubble.
    """
    ensure_deployment_tenant_capacity(session)
    # Validate the settings shape against TenantSettings
    # so unknown keys / wrong types fail at the API boundary
    # rather than landing in JSONB and failing later at read time.
    canonical_settings = validate_settings_dict(dict(settings)) if settings else {}
    refuse_unenforceable_realtime_limits(None, stored_resource_policy(canonical_settings))
    tenant = Tenant(
        name=name,
        slug=slug,
        display_name=display_name,
        status="active",
        settings_json=canonical_settings,
    )
    session.add(tenant)
    try:
        session.flush()
    except IntegrityError as exc:
        # Caller owns the transaction (per docstring). Don't
        # roll back here — that would silently discard any
        # work the caller composed before this call. The API
        # layer's ``with get_session()`` context manager
        # rolls back on the propagating HTTPException.
        raise DuplicateTenantError(
            f"A tenant with name={name!r} or slug={slug!r} already exists."
        ) from exc

    # Seed the built-in roles before anyone can be granted access to anything: a
    # grant points at a role_definitions row, so a tenant without them cannot
    # have members at all. Imported here to keep the tenants module free of a
    # module-level dependency on permissions.
    from backend.modules.permissions.role_definitions import seed_builtin_roles

    seed_builtin_roles(session, tenant_id=tenant.id)

    _publish(session, verb="tenant.created", tenant=tenant, actor_id=actor_id)
    logger.info("Tenant created: id=%s slug=%s actor=%s", tenant.id, tenant.slug, actor_id)
    return tenant


def get_tenant_by_id(
    session: Session,
    tenant_id: uuid.UUID,
    *,
    include_deleted: bool = False,
) -> Optional[Tenant]:
    """Fetch by primary key. Returns ``None`` for missing rows
    AND for soft-deleted rows by default — set
    ``include_deleted=True`` for admin tooling that needs to
    surface tombstones."""
    tenant = session.get(Tenant, tenant_id)
    if tenant is None:
        return None
    if not include_deleted and tenant.deleted_at is not None:
        return None
    return tenant


def get_tenant_by_slug(
    session: Session,
    slug: str,
    *,
    include_deleted: bool = False,
) -> Optional[Tenant]:
    """Fetch by slug. Same soft-delete filter as
    :func:`get_tenant_by_id`."""
    stmt = select(Tenant).where(Tenant.slug == slug)
    if not include_deleted:
        stmt = stmt.where(col(Tenant.deleted_at).is_(None))
    return session.scalars(stmt).first()


def list_tenants(
    session: Session,
    *,
    status_filter: Optional[str] = None,
    include_deleted: bool = False,
    limit: int = 100,
    offset: int = 0,
) -> list[Tenant]:
    """List tenants newest-first. Bounded pagination so a
    deployment with many tenants doesn't blow a single
    response."""
    stmt = select(Tenant)
    if status_filter is not None:
        stmt = stmt.where(Tenant.status == status_filter)
    if not include_deleted:
        stmt = stmt.where(col(Tenant.deleted_at).is_(None))
    stmt = stmt.order_by(col(Tenant.created_at).desc()).offset(offset).limit(limit)
    return list(session.scalars(stmt))


def update_tenant_metadata(
    session: Session,
    tenant_id: uuid.UUID,
    *,
    name: Optional[str] = None,
    display_name: Optional[str] = None,
    settings: Optional[dict[str, Any]] = None,
    actor_id: Optional[uuid.UUID] = None,
) -> Tenant:
    """Mutate ``name`` / ``display_name`` / ``settings_json``.
    No-op fields (passed as ``None``) are skipped. Slug + status
    are intentionally not mutable here; status flips go through
    :func:`set_tenant_status`.

    Raises :class:`TenantNotFoundError` if the row is missing
    or soft-deleted, :class:`DuplicateTenantError` if a rename
    collides with another active tenant.
    """
    tenant = get_tenant_by_id(session, tenant_id)
    if tenant is None:
        raise TenantNotFoundError(f"Tenant {tenant_id} not found")

    changed = False
    if name is not None and name != tenant.name:
        tenant.name = name
        changed = True
    if display_name is not None and display_name != tenant.display_name:
        tenant.display_name = display_name
        changed = True
    if settings is not None:
        # Same validation as create_tenant. Also
        # re-canonicalizes (drops default fields) so a payload of
        # ``{"description": ""}`` round-trips to ``{}`` rather
        # than persisting an empty-string description.
        canonical = validate_settings_dict(dict(settings))
        if canonical != tenant.settings_json:
            refuse_unenforceable_realtime_limits(
                stored_resource_policy(tenant.settings_json),
                stored_resource_policy(canonical),
            )
            tenant.settings_json = canonical
            changed = True

    if not changed:
        return tenant

    session.add(tenant)
    try:
        session.flush()
    except IntegrityError as exc:
        # Same caller-owned-tx posture as create_tenant.
        raise DuplicateTenantError(
            f"Cannot rename: a tenant with name={name!r} already exists."
        ) from exc

    _publish(session, verb="tenant.updated", tenant=tenant, actor_id=actor_id)
    return tenant


def set_tenant_status(
    session: Session,
    tenant_id: uuid.UUID,
    new_status: str,
    *,
    actor_id: Optional[uuid.UUID] = None,
) -> Tenant:
    """State-machine guarded status flip.

    - ``active`` <-> ``suspended`` allowed in either direction.
    - either may transition to ``deleted`` (soft-delete; stamps
      ``deleted_at``).
    - ``deleted`` is terminal; any flip out raises
      :class:`IllegalTenantTransitionError`.

    Emits ``tenant.suspended`` / ``tenant.restored`` /
    ``tenant.deleted`` accordingly.
    """
    if new_status not in _ALLOWED_TRANSITIONS:
        raise ValueError(f"new_status must be one of: {', '.join(sorted(_ALLOWED_TRANSITIONS))}")
    # Look up including deleted rows so the caller gets the
    # IllegalTenantTransitionError rather than a misleading
    # TenantNotFoundError when poking at a tombstone.
    tenant = get_tenant_by_id(session, tenant_id, include_deleted=True)
    if tenant is None:
        raise TenantNotFoundError(f"Tenant {tenant_id} not found")
    current = tenant.status

    if new_status == current:
        # Idempotent — no-op, no event.
        return tenant

    allowed = _ALLOWED_TRANSITIONS.get(current, frozenset())
    if new_status not in allowed:
        raise IllegalTenantTransitionError(
            f"Cannot transition tenant from {current!r} to {new_status!r}; "
            f"allowed: {sorted(allowed) or 'none (terminal state)'}"
        )

    verb_map = {
        "suspended": "tenant.suspended",
        "active": "tenant.restored",
        "deleted": "tenant.deleted",
    }
    tenant.status = new_status
    tenant.deleted_at = utcnow() if new_status == "deleted" else None
    session.add(tenant)
    session.flush()

    _publish(
        session,
        verb=verb_map[new_status],
        tenant=tenant,
        actor_id=actor_id,
        extra_payload={"prior_status": current},
    )
    logger.info(
        "Tenant %s status: %s -> %s actor=%s",
        tenant.id,
        current,
        new_status,
        actor_id,
    )
    return tenant


__all__ = [
    "DuplicateTenantError",
    "IllegalTenantTransitionError",
    "InvalidTenantSettingsError",
    "TenantError",
    "TenantNotFoundError",
    "create_tenant",
    "get_tenant_by_id",
    "get_tenant_by_slug",
    "list_tenants",
    "set_tenant_status",
    "update_tenant_metadata",
    "validate_settings_dict",
]
