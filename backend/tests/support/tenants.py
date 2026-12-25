"""Organizations that exist, for the people and projects a test puts in them."""

from __future__ import annotations

import uuid

from sqlmodel import Session

from backend.models.tenants.tenants import Tenant


def add_tenant(
    session: Session, name: str = "Organization", *, tenant_id: uuid.UUID | None = None
) -> uuid.UUID:
    """Insert an active organization, with its built-in roles, and return its id."""
    tenant = Tenant(
        id=tenant_id or uuid.uuid4(),
        name=f"{name} {uuid.uuid4().hex[:8]}",
        slug=f"test-{uuid.uuid4().hex}",
    )
    session.add(tenant)
    session.flush()
    return tenant.id
