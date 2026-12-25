"""Add the tabular materialization resume cursor.

Revision ID: 0499
Revises: 0498

A killed materialization worker used to cost the whole run: recovery
requeues the SAME run row, but every attempt restarted from row zero, so a
large run interrupted near its end re-materialized every row it had
already committed through the fenced phase boundaries. This table records,
once per run, how far the committed prefix reaches. It is written inside
the same fenced transaction as each row batch, so ``rows_committed`` can
never claim rows whose outputs rolled back.

The two fingerprint columns are what make skipping safe: a resumed attempt
must be reading the same stream (``stream_fingerprint`` covers the live
transaction, mapping version, aggregation, identity columns, and schema)
in the same order (``head_row_keys_checksum`` is recomputed from the
stream's first rows at resume time). Any mismatch deletes the cursor and
the attempt restarts from row zero -- the pre-cursor behavior.

One row per run: PK is the run id, CASCADE with the run row. Deleted on
successful completion in the terminal transaction.

Also adds the expression index the run-to-projection-run linkage has always
needed: every materialization attempt already runs an UPDATE keyed on
``metadata_json->>'tabular_materialization_run_id'`` (superseding a dead
predecessor's projection run), and resume verification reads the same key.
Both were sequential scans over ``ontology_projection_runs``, which grows
with every projection tenant-wide -- the same planner shape the policy-probe
work fixed with an expression btree.
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

from backend.migrations.concurrent_indexes import (
    drop_index_concurrently,
    ensure_index_concurrently,
)

revision: str = "0499"
down_revision: Union[str, None] = "0498"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "tabular_materialization_run_cursors",
        sa.Column("run_id", sa.Uuid(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("rows_committed", sa.Integer(), nullable=False),
        sa.Column("batch_seq", sa.Integer(), nullable=False),
        sa.Column("stream_fingerprint", sa.String(length=64), nullable=False),
        sa.Column("head_row_keys_checksum", sa.String(length=64), nullable=False),
        sa.Column("projection_run_id", sa.Uuid(), nullable=True),
        sa.ForeignKeyConstraint(
            ["run_id"],
            ["tabular_ontology_materialization_runs.id"],
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["projection_run_id"],
            ["ontology_projection_runs.id"],
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("run_id"),
    )
    # The SET NULL FK is enforced on projection-run deletes; without an index
    # each such delete sequentially scans this table (migration 0403's lesson,
    # cheap here because the table holds at most one row per active run).
    op.create_index(
        "ix_tabular_materialization_run_cursors_projection_run",
        "tabular_materialization_run_cursors",
        ["projection_run_id"],
    )
    ensure_index_concurrently(
        op,
        index_name="ix_ontology_projection_runs_tabular_run",
        table_name="ontology_projection_runs",
        columns=[sa.text("(metadata_json ->> 'tabular_materialization_run_id')")],
        expected_fragments=("tabular_materialization_run_id",),
        where=sa.text("(metadata_json ->> 'tabular_materialization_run_id') IS NOT NULL"),
    )


def downgrade() -> None:
    drop_index_concurrently(op, "ix_ontology_projection_runs_tabular_run")
    op.drop_index(
        "ix_tabular_materialization_run_cursors_projection_run",
        table_name="tabular_materialization_run_cursors",
    )
    op.drop_table("tabular_materialization_run_cursors")
