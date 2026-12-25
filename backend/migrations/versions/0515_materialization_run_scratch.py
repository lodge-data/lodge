"""Run-scoped scratch ledgers for the tabular materialization row loop.

Revision ID: 0515
Revises: 0514

The row loop kept every cross-batch accumulator in Python for the life of
the run -- seen row keys, materialized entity ids, relationship keys and
edge ids, interval-stamped edge keys, deferred self-referential edges --
which grew with the whole table while the rows themselves streamed. These
unlogged tables hold the same facts, written inside the same fenced transaction as
each row batch, so dedup, stale cleanup, and finalization query them in
bounded windows and nothing proportional to the table stays resident.

Rows are preserved across a killed attempt when its fenced cursor resumes,
cleared when no valid cursor can be resumed, and reclaimed in bounded commits
after the run becomes terminal. The run id leads every primary key, so both
reclamation and the run-row cascade are indexed.

Unlogged storage avoids turning transient bookkeeping into production WAL and
replica traffic. PostgreSQL truncates these tables after a database crash; a
cursor without its scratch prefix is rejected and the mapping safely reruns.
"""

from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0515"
down_revision: Union[str, None] = "0514"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

_RUNS = "tabular_ontology_materialization_runs"


def upgrade() -> None:
    op.add_column(
        _RUNS,
        sa.Column("active_stage_started_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.add_column(
        _RUNS,
        sa.Column("active_stage_heartbeat_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.add_column(
        "tabular_materialization_run_cursors",
        sa.Column("failure_count", sa.Integer(), nullable=False, server_default="0"),
    )
    op.add_column(
        "tabular_materialization_run_cursors",
        sa.Column("identifier_claim_count", sa.Integer(), nullable=False, server_default="0"),
    )
    op.add_column(
        "tabular_materialization_run_cursors",
        sa.Column(
            "restart_cleanup_pending",
            sa.Boolean(),
            nullable=False,
            server_default=sa.text("false"),
        ),
    )
    op.add_column(
        "tabular_materialization_run_cursors",
        sa.Column(
            "scratch_generation",
            sa.Uuid(),
            nullable=False,
            server_default=sa.text("gen_random_uuid()"),
        ),
    )
    op.add_column(
        "tabular_materialization_run_cursors",
        sa.Column(
            "failure_samples",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=False,
            server_default=sa.text("'[]'::jsonb"),
        ),
    )
    op.create_table(
        "tabular_materialization_run_entities",
        sa.Column("run_id", sa.Uuid(), nullable=False),
        sa.Column("generation", sa.Uuid(), nullable=False),
        sa.Column("ordinal", sa.BigInteger(), nullable=False),
        sa.Column("row_key", sa.Text(), nullable=False),
        sa.Column("entity_id", sa.Uuid(), nullable=False),
        sa.Column("contribution_id", sa.Uuid(), nullable=False),
        sa.Column("is_new", sa.Boolean(), nullable=False, server_default=sa.text("false")),
        sa.Column(
            "compiled_existing", sa.Boolean(), nullable=False, server_default=sa.text("false")
        ),
        sa.Column("changed", sa.Boolean(), nullable=False, server_default=sa.text("false")),
        sa.Column("property_purged", sa.Boolean(), nullable=False, server_default=sa.text("false")),
        sa.ForeignKeyConstraint(["run_id"], [f"{_RUNS}.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("run_id", "generation", "ordinal"),
        prefixes=["UNLOGGED"],
    )
    op.create_index(
        "ix_tabular_materialization_run_entities_row_key",
        "tabular_materialization_run_entities",
        ["run_id", "generation", "row_key"],
    )
    op.create_index(
        "ix_tabular_materialization_run_entities_entity",
        "tabular_materialization_run_entities",
        ["run_id", "generation", "entity_id"],
    )
    op.execute(
        "ALTER TABLE tabular_materialization_run_entities SET "
        "(autovacuum_vacuum_scale_factor = 0.01, autovacuum_vacuum_threshold = 1000, "
        "autovacuum_analyze_scale_factor = 0.02, autovacuum_analyze_threshold = 1000)"
    )
    op.create_table(
        "tabular_materialization_run_keys",
        sa.Column("run_id", sa.Uuid(), nullable=False),
        sa.Column("generation", sa.Uuid(), nullable=False),
        sa.Column("kind", sa.Text(), nullable=False),
        sa.Column("key", sa.Text(), nullable=False),
        sa.Column("is_new", sa.Boolean(), nullable=False, server_default=sa.text("false")),
        sa.ForeignKeyConstraint(["run_id"], [f"{_RUNS}.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("run_id", "generation", "kind", "key"),
        prefixes=["UNLOGGED"],
    )
    op.execute(
        "ALTER TABLE tabular_materialization_run_keys SET "
        "(autovacuum_vacuum_scale_factor = 0.01, autovacuum_vacuum_threshold = 1000, "
        "autovacuum_analyze_scale_factor = 0.02, autovacuum_analyze_threshold = 1000)"
    )
    op.create_table(
        "tabular_materialization_run_deferred_edges",
        sa.Column("run_id", sa.Uuid(), nullable=False),
        sa.Column("generation", sa.Uuid(), nullable=False),
        sa.Column("ordinal", sa.BigInteger(), nullable=False),
        sa.Column("mapping_ordinal", sa.Integer(), nullable=False),
        sa.Column("target_row_key", sa.Text(), nullable=False),
        sa.Column("payload", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.ForeignKeyConstraint(["run_id"], [f"{_RUNS}.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("run_id", "generation", "ordinal"),
        prefixes=["UNLOGGED"],
    )
    op.execute(
        "ALTER TABLE tabular_materialization_run_deferred_edges SET "
        "(autovacuum_vacuum_scale_factor = 0.01, autovacuum_vacuum_threshold = 1000, "
        "autovacuum_analyze_scale_factor = 0.02, autovacuum_analyze_threshold = 1000)"
    )
    op.create_table(
        "tabular_materialization_scratch_telemetry",
        sa.Column("table_kind", sa.Text(), primary_key=True),
        sa.Column("reaper_calls", sa.BigInteger(), nullable=False, server_default="0"),
        sa.Column("rows_reclaimed", sa.BigInteger(), nullable=False, server_default="0"),
        sa.Column("wall_seconds", sa.Float(), nullable=False, server_default="0"),
        sa.Column("cpu_seconds", sa.Float(), nullable=False, server_default="0"),
        sa.Column("errors", sa.BigInteger(), nullable=False, server_default="0"),
        sa.Column("rows_written", sa.BigInteger(), nullable=False, server_default="0"),
        sa.Column("backlog_estimate", sa.BigInteger(), nullable=False, server_default="0"),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
    )
    op.execute(
        "INSERT INTO tabular_materialization_scratch_telemetry (table_kind) VALUES "
        "('entities'), ('keys'), ('deferred_edges')"
    )


def downgrade() -> None:
    op.execute("DROP TABLE IF EXISTS tabular_materialization_scratch_telemetry")
    op.drop_table("tabular_materialization_run_deferred_edges")
    op.drop_table("tabular_materialization_run_keys")
    op.drop_index(
        "ix_tabular_materialization_run_entities_entity",
        table_name="tabular_materialization_run_entities",
    )
    op.drop_index(
        "ix_tabular_materialization_run_entities_row_key",
        table_name="tabular_materialization_run_entities",
    )
    op.drop_table("tabular_materialization_run_entities")
    op.drop_column("tabular_materialization_run_cursors", "failure_samples")
    op.drop_column("tabular_materialization_run_cursors", "scratch_generation")
    op.drop_column("tabular_materialization_run_cursors", "restart_cleanup_pending")
    op.drop_column("tabular_materialization_run_cursors", "identifier_claim_count")
    op.drop_column("tabular_materialization_run_cursors", "failure_count")
    op.execute(f"ALTER TABLE {_RUNS} DROP COLUMN IF EXISTS active_stage_heartbeat_at")
    op.execute(f"ALTER TABLE {_RUNS} DROP COLUMN IF EXISTS active_stage_started_at")
