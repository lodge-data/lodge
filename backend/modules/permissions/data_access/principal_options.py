"""People, guests and service accounts an access check can be run for, by tenant."""

from __future__ import annotations

import uuid
from typing import Any

from sqlalchemy import text
from sqlmodel import Session

# (response key, table, display expression, extra condition). Tables that a
# deployment does not install are skipped rather than failing the whole list.
_PRINCIPAL_SOURCES = (
    ("service_accounts", "service_accounts", "name", "deactivated_at IS NULL"),
    ("guests", "guests", "coalesce(display_name,email)", "status='active'"),
)


def list_principals(
    session: Session, tenant_id: uuid.UUID | None, actor_id: str | uuid.UUID
) -> dict[str, list[dict[str, Any]]]:
    """Active users, guests and service accounts in ``tenant_id``.

    A tenant-less system administrator is included as themselves so they can
    check their own access in any tenant they administer.
    """
    principals: dict[str, list[dict[str, Any]]] = {
        "users": [
            dict(row)
            for row in session.execute(
                text(
                    "SELECT id, coalesce(display_name, email) AS name FROM users "
                    "WHERE is_active AND (tenant_id IS NOT DISTINCT FROM :tenant OR "
                    "(id=:actor AND tenant_id IS NULL AND is_admin)) ORDER BY name"
                ),
                {"tenant": tenant_id, "actor": str(actor_id)},
            ).mappings()
        ]
    }
    for key, table, label, condition in _PRINCIPAL_SOURCES:
        principals[key] = []
        if session.scalar(text("SELECT to_regclass(:t)"), {"t": table}):
            principals[key] = [
                dict(row)
                for row in session.execute(
                    text(
                        f"SELECT id,{label} AS name FROM {table} "
                        f"WHERE tenant_id IS NOT DISTINCT FROM :tenant AND {condition} "
                        "ORDER BY name"
                    ),
                    {"tenant": tenant_id},
                ).mappings()
            ]
    return principals
