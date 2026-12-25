"""Queue + lease + progress on tabular materialization runs.

Materializing a large table runs for minutes. It was executed synchronously
inside the HTTP request, so the proxy cut the connection long before the
work finished, the operator saw a spinner on a dead request, navigating away
abandoned it, and no progress could be reported because nothing was written
until the very end.

These columns let the run be queued to the worker and observed while it
executes: a lease (same shape entity-resolution runs use) so exactly one
worker owns a run and a stale claim can be reclaimed, plus coarse stage and
row progress for the UI to poll.

Expand-only, per docs/operations/zero-downtime-deploys.md: every column is nullable or
defaulted, so code deployed before this migration keeps working against the
new schema during a rolling cutover.

Revision ID: 0382
Revises: 0381
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import UUID as PG_UUID

revision = "0382"
down_revision = "0381"
branch_labels = None
depends_on = None

_TABLE = "tabular_ontology_materialization_runs"


def upgrade() -> None:
    op.add_column(_TABLE, sa.Column("lease_token", PG_UUID(as_uuid=True), nullable=True))
    op.add_column(
        _TABLE,
        sa.Column("lease_expires_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.add_column(_TABLE, sa.Column("stage", sa.String(length=64), nullable=True))
    op.add_column(
        _TABLE,
        sa.Column("rows_processed", sa.Integer(), nullable=False, server_default="0"),
    )
    op.add_column(
        _TABLE,
        sa.Column("rows_total", sa.Integer(), nullable=False, server_default="0"),
    )
    op.add_column(_TABLE, sa.Column("error", sa.Text(), nullable=True))
    # Reclaiming a stale lease scans by expiry; keep it cheap and only over
    # rows that actually hold one.
    op.create_index(
        "ix_tabular_mat_runs_lease_expiry",
        _TABLE,
        ["lease_expires_at"],
        postgresql_where=sa.text("lease_expires_at IS NOT NULL"),
    )


def downgrade() -> None:
    op.drop_index("ix_tabular_mat_runs_lease_expiry", table_name=_TABLE)
    for column in (
        "error",
        "rows_total",
        "rows_processed",
        "stage",
        "lease_expires_at",
        "lease_token",
    ):
        op.drop_column(_TABLE, column)
