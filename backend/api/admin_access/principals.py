"""Resolve named people, guests and service accounts inside the admitted tenant."""

import uuid

from fastapi import HTTPException
from sqlalchemy import text
from sqlmodel import Session

_TABLES = {
    "user": ("users", "display_name", "email", "is_active"),
    "service_account": ("service_accounts", "name", "NULL::text", "deactivated_at IS NULL"),
    "guest": ("guests", "coalesce(display_name,email,'Guest')", "email", "status='active'"),
}


def named_principal(
    session: Session,
    tenant_id: uuid.UUID | None,
    kind: str,
    identifier: str,
    *,
    actor_id: str | uuid.UUID,
) -> dict:
    try:
        principal = uuid.UUID(identifier)
        table, label, email, active = _TABLES[kind]
    except (ValueError, KeyError):
        raise HTTPException(status_code=404, detail="Person or account not found") from None
    if not session.scalar(text("SELECT to_regclass(:t)"), {"t": table}):
        raise HTTPException(status_code=404, detail="Person or account not found")
    scope = "tenant_id IS NOT DISTINCT FROM :t"
    if kind == "user":
        scope = f"({scope} OR (id=:actor AND tenant_id IS NULL AND is_admin))"
    row = (
        session.execute(
            text(
                f"SELECT id,{label} AS display_name,{email} AS email FROM {table} "
                f"WHERE id=:id AND {scope} AND {active}"
            ),
            {"id": principal, "t": tenant_id, "actor": actor_id},
        )
        .mappings()
        .one_or_none()
    )
    if row is None:
        raise HTTPException(status_code=404, detail="Person or account not found")
    return dict(row)
