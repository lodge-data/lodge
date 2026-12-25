"""Create default tenant and backfill legacy tenantless rows.

Revision ID: 0265
Revises: 0264
Create Date: 2026-06-06 13:45:00.000000
"""

from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0265"
down_revision: Union[str, None] = "0264"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

DEFAULT_TENANT_ID = "00000000-0000-4000-8000-000000000001"
DEFAULT_TENANT_NAME = "Default Tenant"
DEFAULT_TENANT_SLUG = "default"
_BACKFILL_EXCLUDED_TABLES = {
    "tenants",
    # Audit rows are hash-chained over tenant_id. Updating historical audit rows
    # would correctly register as tampering, so legacy system rows remain tenantless.
    "audit_log",
}


def _quote_ident(name: str) -> str:
    return '"' + name.replace('"', '""') + '"'


def _tenant_scoped_tables(bind: sa.Connection) -> list[str]:
    inspector = sa.inspect(bind)
    names: list[str] = []
    for table_name in inspector.get_table_names():
        if table_name in _BACKFILL_EXCLUDED_TABLES:
            continue
        columns = {column["name"] for column in inspector.get_columns(table_name)}
        if "tenant_id" in columns:
            names.append(table_name)
    return sorted(names)


def _ensure_default_tenant(bind: sa.Connection) -> str:
    bind.execute(
        sa.text(
            """
            INSERT INTO tenants (
                id, name, slug, display_name, status, settings_json, created_at, updated_at
            )
            VALUES (
                CAST(:tenant_id AS uuid),
                :name,
                :slug,
                :display_name,
                'active',
                CAST(:settings_json AS jsonb),
                now(),
                now()
            )
            ON CONFLICT DO NOTHING
            """
        ),
        {
            "tenant_id": DEFAULT_TENANT_ID,
            "name": DEFAULT_TENANT_NAME,
            "slug": DEFAULT_TENANT_SLUG,
            "display_name": "Default Tenant",
            "settings_json": '{"description":"Default tenant for existing Lodge data."}',
        },
    )
    tenant_id = bind.execute(
        sa.text(
            """
            SELECT id
            FROM tenants
            WHERE deleted_at IS NULL
              AND (slug = :slug OR id = CAST(:tenant_id AS uuid))
            ORDER BY CASE WHEN slug = :slug THEN 0 ELSE 1 END, created_at, id
            LIMIT 1
            """
        ),
        {"tenant_id": DEFAULT_TENANT_ID, "slug": DEFAULT_TENANT_SLUG},
    ).scalar_one_or_none()
    if tenant_id is None:
        raise RuntimeError("default tenant backfill could not create or locate a tenant")
    return str(tenant_id)


def upgrade() -> None:
    bind = op.get_bind()
    if not sa.inspect(bind).has_table("tenants"):
        return

    tenant_id = _ensure_default_tenant(bind)

    for table_name in _tenant_scoped_tables(bind):
        bind.execute(
            sa.text(
                f"""
                UPDATE {_quote_ident(table_name)}
                SET tenant_id = CAST(:tenant_id AS uuid)
                WHERE tenant_id IS NULL
                """
            ),
            {"tenant_id": tenant_id},
        )


def downgrade() -> None:
    bind = op.get_bind()
    if not sa.inspect(bind).has_table("tenants"):
        return

    for table_name in _tenant_scoped_tables(bind):
        bind.execute(
            sa.text(
                f"""
                UPDATE {_quote_ident(table_name)}
                SET tenant_id = NULL
                WHERE tenant_id = CAST(:tenant_id AS uuid)
                """
            ),
            {"tenant_id": DEFAULT_TENANT_ID},
        )

    bind.execute(
        sa.text("DELETE FROM tenants WHERE id = CAST(:tenant_id AS uuid)"),
        {"tenant_id": DEFAULT_TENANT_ID},
    )
