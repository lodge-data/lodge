"""Re-backfill tenantless rows to the default tenant.

Migration 0265 created the default tenant and backfilled every
tenant_id NULL row, but write paths without an ambient tenant scope
(background workers, scripts) kept producing NULL rows afterwards.
Those rows are invisible to tenant-scoped readers. The ORM-level
tenant write guard (backend/models/base.py) now stops new NULL rows;
this migration cleans up the ones written between 0265 and the guard.

The tenants table itself and audit_log remain excluded as in 0265
(audit rows are hash-chained over tenant_id; rewriting history would
register as tampering). System registries whose NULL scope is deliberate
must also be excluded.

Revision ID: 0342
Revises: 0341
Create Date: 2026-07-02 00:00:00.000000
"""

from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0342"
down_revision: Union[str, None] = "0341"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

DEFAULT_TENANT_ID = "00000000-0000-4000-8000-000000000001"
DEFAULT_TENANT_NAME = "Default Tenant"
DEFAULT_TENANT_SLUG = "default"
_BACKFILL_EXCLUDED_TABLES = {
    "tenants",
    "audit_log",
    # NULL is the deliberate system scope for canonical lineage edge types.
    # Tenant registries inherit these rows; assigning them to the default
    # tenant makes every other tenant reject built-in edge types.
    "asset_edge_type_definitions",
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
        raise RuntimeError("tenant re-backfill could not create or locate a tenant")
    return str(tenant_id)


def upgrade() -> None:
    bind = op.get_bind()
    if not sa.inspect(bind).has_table("tenants"):
        return

    tenant_id = _ensure_default_tenant(bind)

    for table_name in _tenant_scoped_tables(bind):
        # A NULL-tenant row can collide with an existing default-tenant row on
        # a (tenant_id, ...) unique constraint (e.g. identity_namespaces has
        # both a NULL "doi" and a default-tenant "doi"). The blanket UPDATE
        # then aborts the whole migration - and with it every deploy. Fall
        # back to per-row updates and leave colliding rows NULL: that is the
        # pre-0342 status quo for exactly those rows, and the ORM write guard
        # prevents new ones; the stragglers are duplicates needing a manual
        # merge, not a backfill.
        quoted = _quote_ident(table_name)
        try:
            with bind.begin_nested():
                bind.execute(
                    sa.text(
                        f"""
                        UPDATE {quoted}
                        SET tenant_id = CAST(:tenant_id AS uuid)
                        WHERE tenant_id IS NULL
                        """
                    ),
                    {"tenant_id": tenant_id},
                )
        except sa.exc.IntegrityError:
            row_ids = [
                row[0]
                for row in bind.execute(
                    sa.text(f"SELECT id FROM {quoted} WHERE tenant_id IS NULL")
                )
            ]
            skipped = 0
            for row_id in row_ids:
                try:
                    with bind.begin_nested():
                        bind.execute(
                            sa.text(
                                f"""
                                UPDATE {quoted}
                                SET tenant_id = CAST(:tenant_id AS uuid)
                                WHERE id = :row_id AND tenant_id IS NULL
                                """
                            ),
                            {"tenant_id": tenant_id, "row_id": row_id},
                        )
                except sa.exc.IntegrityError:
                    skipped += 1
            if skipped:
                print(
                    f"0342: left {skipped} NULL-tenant row(s) in {table_name} "
                    "(would collide with an existing tenanted duplicate)"
                )


def downgrade() -> None:
    # Rows backfilled here are indistinguishable from rows that always
    # carried the default tenant, so the backfill is not reversible.
    pass
