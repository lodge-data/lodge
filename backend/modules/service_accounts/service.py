"""Service account lifecycle helpers."""

from __future__ import annotations

import uuid
from datetime import datetime, timezone
from typing import Optional

from sqlmodel import Session, select

from backend.models.access.service_accounts import ServiceAccount


class ServiceAccountNotFoundError(LookupError):
    """Raised when a lookup/mutate target doesn't exist or is
    already deactivated. Endpoint layer translates to 404 rather
    than 403 so the endpoint doesn't double as a presence oracle.
    """


def create_service_account(
    session: Session,
    *,
    name: str,
    description: Optional[str],
    created_by: uuid.UUID,
    tenant_id: Optional[uuid.UUID] = None,
) -> ServiceAccount:
    """Create a new service account row. Caller owns the commit.

    ``name`` and ``description`` come pre-validated from the
    Pydantic model; this helper doesn't re-trim so caller errors
    aren't silently normalized.
    """
    row = ServiceAccount(
        name=name,
        description=description,
        created_by=created_by,
        tenant_id=tenant_id,
    )
    session.add(row)
    session.flush()
    return row


def get_service_account(
    session: Session,
    *,
    service_account_id: uuid.UUID,
    include_deactivated: bool = False,
) -> Optional[ServiceAccount]:
    """Load one row by id. Returns ``None`` when missing or
    deactivated (unless ``include_deactivated=True``). Used by
    the auth path when resolving a service-account-owned API key
    — a deactivated account's keys should stop admitting the
    moment the account is deactivated, without relying on a
    separate key-revocation sweep.
    """
    stmt = select(ServiceAccount).where(ServiceAccount.id == service_account_id)
    if not include_deactivated:
        stmt = stmt.where(ServiceAccount.deactivated_at.is_(None))
    return session.scalars(stmt).first()


def list_service_accounts(
    session: Session,
    *,
    include_deactivated: bool = False,
    tenant_id: Optional[uuid.UUID] = None,
) -> list[ServiceAccount]:
    """Return service accounts in newest-first order."""
    stmt = select(ServiceAccount).order_by(ServiceAccount.created_at.desc())
    if not include_deactivated:
        stmt = stmt.where(ServiceAccount.deactivated_at.is_(None))
    if tenant_id is not None:
        stmt = stmt.where(ServiceAccount.tenant_id == tenant_id)
    return list(session.scalars(stmt).all())


def update_service_account(
    session: Session,
    *,
    service_account_id: uuid.UUID,
    name: Optional[str] = None,
    description: Optional[str] = None,
) -> ServiceAccount:
    """Rename/relabel a service account. Raises
    :class:`ServiceAccountNotFoundError` when the row is missing
    or deactivated. ``description=None`` is the "don't touch"
    sentinel — passing an empty string explicitly clears the
    description.
    """
    row = get_service_account(session, service_account_id=service_account_id)
    if row is None:
        raise ServiceAccountNotFoundError(f"service account {service_account_id} not found")
    changed = False
    if name is not None and name != row.name:
        row.name = name
        changed = True
    if description is not None and description != (row.description or ""):
        row.description = description or None
        changed = True
    if changed:
        session.add(row)
        session.flush()
    return row


def deactivate_service_account(
    session: Session,
    *,
    service_account_id: uuid.UUID,
) -> ServiceAccount:
    """Mark a service account deactivated. Non-idempotent: a
    second call on an already-deactivated row raises 404 so an
    attacker can't probe "did this id ever exist?". Does NOT
    cascade-revoke the account's API keys at the DB level —
    readers MUST call :func:`get_service_account` to confirm the
    owning account is still active before admitting a
    service-account-owned key (see auth.py).
    """
    stmt = select(ServiceAccount).where(ServiceAccount.id == service_account_id)
    row = session.scalars(stmt).first()
    if row is None or row.deactivated_at is not None:
        raise ServiceAccountNotFoundError(
            f"service account {service_account_id} not found or already deactivated"
        )
    row.deactivated_at = datetime.now(timezone.utc)
    session.add(row)
    session.flush()
    return row
