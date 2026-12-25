"""Persist exact pre-hydration relationship join matches for retry.

Revision ID: 0534
Revises: 0533
"""

from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0534"
down_revision: Union[str, None] = "0533"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

_RUNS = "tabular_ontology_materialization_runs"
_CURSORS = "tabular_materialization_join_preparation_cursors"
_MATCHES = "tabular_materialization_prepared_join_matches"


def upgrade() -> None:
    op.create_table(
        _CURSORS,
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("run_id", sa.Uuid(), nullable=False),
        sa.Column("generation", sa.Uuid(), nullable=False),
        sa.Column("context_fingerprint", sa.String(length=64), nullable=False),
        sa.Column("relationship_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("match_count", sa.BigInteger(), nullable=False, server_default="0"),
        sa.Column(
            "preparation_complete", sa.Boolean(), nullable=False, server_default=sa.text("false")
        ),
        sa.ForeignKeyConstraint(["run_id"], [f"{_RUNS}.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("run_id"),
    )
    op.create_table(
        _MATCHES,
        sa.Column("run_id", sa.Uuid(), nullable=False),
        sa.Column("generation", sa.Uuid(), nullable=False),
        sa.Column("relationship_ordinal", sa.Integer(), nullable=False),
        sa.Column("source_ordinal", sa.BigInteger(), nullable=False),
        sa.Column("first_join_ordinal", sa.BigInteger(), nullable=False),
        sa.Column("identity_hash", sa.Text(), nullable=False),
        sa.Column("identity_json", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("valid_from_us", sa.BigInteger(), nullable=True),
        sa.Column("valid_to_us", sa.BigInteger(), nullable=True),
        sa.ForeignKeyConstraint(["run_id"], [f"{_RUNS}.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint(
            "run_id",
            "generation",
            "relationship_ordinal",
            "source_ordinal",
            "first_join_ordinal",
        ),
        prefixes=["UNLOGGED"],
    )
    op.execute(
        f"ALTER TABLE {_MATCHES} SET "
        "(autovacuum_vacuum_scale_factor = 0.01, autovacuum_vacuum_threshold = 1000, "
        "autovacuum_analyze_scale_factor = 0.02, autovacuum_analyze_threshold = 1000)"
    )
    op.execute(
        "INSERT INTO tabular_materialization_scratch_telemetry (table_kind) "
        "VALUES ('prepared_join_matches') ON CONFLICT (table_kind) DO NOTHING"
    )


def downgrade() -> None:
    op.drop_table(_MATCHES)
    op.drop_table(_CURSORS)
    op.execute(
        "DELETE FROM tabular_materialization_scratch_telemetry "
        "WHERE table_kind = 'prepared_join_matches'"
    )
