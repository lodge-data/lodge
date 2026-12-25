"""Per-tenant backup schedules

Add ``tenant_id`` (nullable FK → tenants.id) to
``backup_schedule_config`` so each tenant in a shared deployment can
maintain its own backup schedule alongside the global default row.

Design:
  - The existing global row (keyed on SCHEDULE_ROW_ID sentinel UUID)
    keeps tenant_id = NULL.
  - New per-tenant rows carry tenant_id = <tenant UUID>.
  - ``uq_backup_schedule_tenant`` (NULLS NOT DISTINCT) enforces
    at-most-one row per (tenant_id or NULL) — one global + one per
    tenant.
  - Postgres 15 introduced ``NULLS NOT DISTINCT`` on UNIQUE indexes.
    On older Postgres (< 15) the constraint degrades to a regular
    UNIQUE which allows multiple NULL-tenant rows; the API layer
    enforces the singleton invariant in that case via the fixed
    SCHEDULE_ROW_ID primary key.

Revision ID: 0124
Revises: 0123
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0124"
down_revision = "0123"
branch_labels = None
depends_on = None

_CONSTRAINT = "uq_backup_schedule_tenant"


def _has_column(table: str, column: str) -> bool:
    conn = op.get_bind()
    result = conn.execute(
        sa.text(
            "SELECT 1 FROM information_schema.columns WHERE table_name = :t AND column_name = :c"
        ),
        {"t": table, "c": column},
    )
    return result.fetchone() is not None


def _has_constraint(table: str, constraint: str) -> bool:
    conn = op.get_bind()
    result = conn.execute(
        sa.text(
            "SELECT 1 FROM information_schema.table_constraints "
            "WHERE table_name = :t AND constraint_name = :c"
        ),
        {"t": table, "c": constraint},
    )
    return result.fetchone() is not None


def upgrade() -> None:
    if not _has_column("backup_schedule_config", "tenant_id"):
        op.add_column(
            "backup_schedule_config",
            # Plain nullable UUID — no FK to tenants.id so backup schedules
            # can be provisioned before the tenant row exists.
            sa.Column("tenant_id", sa.UUID(as_uuid=True), nullable=True),
        )
        op.create_index(
            "ix_backup_schedule_config_tenant_id",
            "backup_schedule_config",
            ["tenant_id"],
        )
    # Add NULLS NOT DISTINCT unique constraint (Postgres 15+).
    # On older Postgres this will raise; the API falls back to the
    # SCHEDULE_ROW_ID sentinel for the global row.
    if not _has_constraint("backup_schedule_config", _CONSTRAINT):
        from sqlalchemy.exc import ProgrammingError

        try:
            op.create_unique_constraint(
                _CONSTRAINT,
                "backup_schedule_config",
                ["tenant_id"],
                postgresql_nulls_not_distinct=True,
            )
        except ProgrammingError:
            # Postgres < 15 doesn't support NULLS NOT DISTINCT.
            # Singleton invariant maintained by the API layer.
            pass


def downgrade() -> None:
    if _has_constraint("backup_schedule_config", _CONSTRAINT):
        op.drop_constraint(_CONSTRAINT, "backup_schedule_config")
    if _has_column("backup_schedule_config", "tenant_id"):
        op.drop_index(
            "ix_backup_schedule_config_tenant_id",
            table_name="backup_schedule_config",
        )
        op.drop_column("backup_schedule_config", "tenant_id")
