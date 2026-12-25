"""Make queued tabular materialization dispatch idempotent and recoverable."""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0389"
down_revision = "0388"
branch_labels = None
depends_on = None

_TABLE = "tabular_ontology_materialization_runs"
_ACTIVE_INDEX = "uq_tabular_ontology_runs_active_mapping"


def upgrade() -> None:
    op.add_column(
        _TABLE,
        sa.Column(
            "execution_options",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=False,
            server_default=sa.text("'{}'::jsonb"),
        ),
    )
    op.add_column(
        _TABLE,
        sa.Column("cancel_requested_at", sa.DateTime(), nullable=True),
    )
    op.create_index(
        "ix_tabular_ontology_runs_cancel_requested",
        _TABLE,
        ["cancel_requested_at"],
    )
    op.execute(
        sa.text(
            f"""
            WITH ranked AS (
                SELECT
                    id,
                    row_number() OVER (
                        PARTITION BY mapping_id
                        ORDER BY created_at DESC, id DESC
                    ) AS active_rank
                FROM {_TABLE}
                WHERE status IN ('queued', 'running')
            )
            UPDATE {_TABLE} AS runs
            SET
                status = 'failed',
                stage = 'failed',
                completed_at = now(),
                error = COALESCE(
                    runs.error,
                    'Superseded duplicate active run during durable dispatch migration.'
                ),
                lease_token = NULL,
                lease_expires_at = NULL,
                updated_at = now()
            FROM ranked
            WHERE runs.id = ranked.id
              AND ranked.active_rank > 1
            """
        )
    )
    op.create_index(
        _ACTIVE_INDEX,
        _TABLE,
        ["mapping_id"],
        unique=True,
        postgresql_where=sa.text("status IN ('queued', 'running')"),
    )


def downgrade() -> None:
    op.drop_index(_ACTIVE_INDEX, table_name=_TABLE)
    op.drop_index(
        "ix_tabular_ontology_runs_cancel_requested",
        table_name=_TABLE,
        if_exists=True,
    )
    op.drop_column(_TABLE, "cancel_requested_at", if_exists=True)
    op.drop_column(_TABLE, "execution_options")
