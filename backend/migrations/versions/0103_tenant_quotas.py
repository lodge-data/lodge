"""tenant_quotas

Revision ID: 0103
Revises: 0102
Create Date: 2026-04-28 00:00:00.000000

Per-tenant per-metric quota limits. Reads against the
``usage_events`` stream compute current usage; this
table holds the operator-configured caps.

CHECK constraints:
- ``metric`` matches the canonical usage metric set
- ``limit_value > 0`` — a zero or negative cap is a misconfiguration
- ``period`` ∈ (``monthly``, ``daily``, ``hourly``, ``total``)

Unique on (tenant_id, metric, period) so an operator can't define
two competing quotas for the same scope. ``nulls_not_distinct=True``
isn't applicable here — ``tenant_id`` is NOT NULL by design (the
instance-default tenant has no billing scope to enforce against).

The ``enabled`` flag lets operators temporarily relax a quota
without losing the configured limit value (vs deleting + re-
creating the row).
"""

from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0103"
down_revision: Union[str, None] = "0102"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def _has_table(name: str) -> bool:
    return sa.inspect(op.get_bind()).has_table(name)


def upgrade() -> None:
    if _has_table("tenant_quotas"):
        return
    op.create_table(
        "tenant_quotas",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column(
            "tenant_id",
            sa.Uuid(),
            sa.ForeignKey("tenants.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("metric", sa.String(length=64), nullable=False),
        sa.Column("limit_value", sa.BigInteger(), nullable=False),
        sa.Column("period", sa.String(length=32), nullable=False),
        sa.Column(
            "enabled",
            sa.Boolean(),
            nullable=False,
            server_default=sa.text("true"),
        ),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column(
            "created_by",
            sa.Uuid(),
            sa.ForeignKey("users.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.CheckConstraint(
            "metric IN ("
            "'storage_bytes',"
            "'compute_ms',"
            "'llm_tokens_input',"
            "'llm_tokens_output',"
            "'api_calls',"
            "'active_users'"
            ")",
            name="ck_tenant_quotas_metric",
        ),
        sa.CheckConstraint(
            "limit_value > 0",
            name="ck_tenant_quotas_limit_positive",
        ),
        sa.CheckConstraint(
            "period IN ('monthly','daily','hourly','total')",
            name="ck_tenant_quotas_period",
        ),
        sa.UniqueConstraint(
            "tenant_id",
            "metric",
            "period",
            name="uq_tenant_quotas_scope",
        ),
    )
    op.create_index(
        "ix_tenant_quotas_tenant_metric",
        "tenant_quotas",
        ["tenant_id", "metric"],
    )


def downgrade() -> None:
    op.drop_index("ix_tenant_quotas_tenant_metric", table_name="tenant_quotas")
    op.drop_table("tenant_quotas")
