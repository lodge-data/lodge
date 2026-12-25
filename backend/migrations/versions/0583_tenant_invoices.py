"""Add monthly tenant invoices, sent allowance alerts, and an unsettled-usage index.

Revision ID: 0583
Revises: 0582

Invoices rate settled ``usage_admissions`` rows for one tenant and month. The
reservation expiry sweep and invoice finalization both look for admissions
without an actual quantity; the partial index keeps that lookup off the
multi-million-row settled history.
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

from backend.migrations.concurrent_indexes import (
    drop_index_concurrently,
    ensure_index_concurrently,
)

revision: str = "0583"
down_revision: Union[str, None] = "0582"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

_UNSETTLED_INDEX = "ix_usage_admission_unsettled"


def _validate_table(expected: sa.Table) -> None:
    """Refuse schema drift when resuming DDL committed before an online index."""
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    actual = inspector.get_columns(expected.name)
    columns_match = [
        (c["name"], c["type"].compile(dialect=bind.dialect), c["nullable"], c["default"])
        for c in actual
    ] == [
        (c.name, c.type.compile(dialect=bind.dialect), c.nullable, None) for c in expected.columns
    ]
    pk_match = inspector.get_pk_constraint(expected.name)["constrained_columns"] == [
        c.name for c in expected.primary_key.columns
    ]
    uniques_match = {
        (c["name"], tuple(c["column_names"]))
        for c in inspector.get_unique_constraints(expected.name)
    } == {
        (c.name, tuple(column.name for column in c.columns))
        for c in expected.constraints
        if isinstance(c, sa.UniqueConstraint)
    }
    foreign_keys = inspector.get_foreign_keys(expected.name)
    fk_match = len(foreign_keys) == 1 and all(
        (
            c["constrained_columns"] == ["tenant_id"]
            and c["referred_table"] == "tenants"
            and c["referred_schema"] in (None, inspector.default_schema_name)
            and c["referred_columns"] == ["id"]
            and c["options"] == {"ondelete": "CASCADE"}
        )
        for c in foreign_keys
    )
    # PostgreSQL canonicalizes IN into ANY; compare its reflected definition,
    # not merely the constraint name (which could hide a weakened predicate).
    checks = {c["name"]: c["sqltext"] for c in inspector.get_check_constraints(expected.name)}
    expected_checks = (
        {
            "ck_tenant_invoice_status": "status::text = ANY "
            "(ARRAY['draft'::character varying, 'finalized'::character varying]::text[])"
        }
        if expected.name == "tenant_invoices"
        else {}
    )
    if not (
        columns_match and pk_match and uniques_match and fk_match and checks == expected_checks
    ):
        raise RuntimeError(f"migration 0583 cannot resume: incompatible {expected.name} schema")


def upgrade() -> None:
    # autocommit_block in the concurrent-index helper commits these tables even
    # when the index later times out. Retries must preserve and validate them.
    invoices = op.create_table(
        "tenant_invoices",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("tenant_id", sa.Uuid(), nullable=False),
        sa.Column("period_start", sa.DateTime(timezone=True), nullable=False),
        sa.Column("period_end", sa.DateTime(timezone=True), nullable=False),
        sa.Column("status", sa.String(length=16), nullable=False),
        sa.Column("total_microusd", sa.BigInteger(), nullable=False),
        sa.Column("lines", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("unsettled", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("generated_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("finalized_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("finalized_by", sa.String(length=320), nullable=True),
        sa.ForeignKeyConstraint(["tenant_id"], ["tenants.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("tenant_id", "period_start", name="uq_tenant_invoice_period"),
        sa.CheckConstraint("status IN ('draft','finalized')", name="ck_tenant_invoice_status"),
        if_not_exists=True,
    )
    _validate_table(invoices)
    alerts = op.create_table(
        "usage_allowance_alerts",
        sa.Column("tenant_id", sa.Uuid(), nullable=False),
        sa.Column("metric", sa.String(length=64), nullable=False),
        sa.Column("window_start", sa.DateTime(timezone=True), nullable=False),
        sa.Column("threshold", sa.Integer(), nullable=False),
        sa.Column("sent_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["tenant_id"], ["tenants.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("tenant_id", "metric", "window_start", "threshold"),
        if_not_exists=True,
    )
    _validate_table(alerts)
    ensure_index_concurrently(
        op,
        index_name=_UNSETTLED_INDEX,
        table_name="usage_admissions",
        columns=["started_at"],
        where=sa.text("actual IS NULL"),
        expected_fragments=("(started_at)", "where (actual is null)"),
    )


def downgrade() -> None:
    drop_index_concurrently(op, _UNSETTLED_INDEX)
    op.drop_table("usage_allowance_alerts")
    op.drop_table("tenant_invoices")
