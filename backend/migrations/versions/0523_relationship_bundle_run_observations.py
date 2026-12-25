"""Accumulate bundled relationship observations per materialization run.

Revision ID: 0523
Revises: 0522
"""

from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0523"
down_revision: Union[str, None] = "0522"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

_TABLE = "tabular_materialization_run_relationship_observations"


def upgrade() -> None:
    op.create_table(
        _TABLE,
        sa.Column("run_id", sa.Uuid(), nullable=False),
        sa.Column("generation", sa.Uuid(), nullable=False),
        sa.Column("mapping_id", sa.Uuid(), nullable=False),
        sa.Column("row_key", sa.Text(), nullable=False),
        sa.Column("relationship_id", sa.Uuid(), nullable=False),
        sa.Column("branch_scope_id", sa.Uuid(), nullable=False),
        sa.Column("bundle_id", sa.Uuid(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("tenant_id", sa.Uuid(), nullable=True),
        sa.Column("project_id", sa.Uuid(), nullable=False),
        sa.Column("project_branch_id", sa.Uuid(), nullable=True),
        sa.Column("projection_run_id", sa.Uuid(), nullable=True),
        sa.Column("relationship_projection_run_id", sa.Uuid(), nullable=True),
        sa.Column("source_entity_id", sa.Uuid(), nullable=False),
        sa.Column("target_entity_id", sa.Uuid(), nullable=False),
        sa.Column("evidence_id", sa.Uuid(), nullable=False),
        sa.Column("mapping_ordinal", sa.SmallInteger(), nullable=False),
        sa.Column("valid_from", sa.DateTime(timezone=True), nullable=True),
        sa.Column("valid_to", sa.DateTime(timezone=True), nullable=True),
        sa.ForeignKeyConstraint(
            ["run_id"],
            ["tabular_ontology_materialization_runs.id"],
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("run_id", "generation", "mapping_id", "row_key", "relationship_id"),
        prefixes=["UNLOGGED"],
    )
    op.create_index(
        "ix_tabular_materialization_run_relationship_observations_bundle",
        _TABLE,
        ["run_id", "generation", "mapping_id", "row_key"],
    )
    op.execute(
        f"ALTER TABLE {_TABLE} SET "
        "(autovacuum_vacuum_scale_factor = 0.01, autovacuum_vacuum_threshold = 1000, "
        "autovacuum_analyze_scale_factor = 0.02, autovacuum_analyze_threshold = 1000)"
    )


def downgrade() -> None:
    op.drop_index(
        "ix_tabular_materialization_run_relationship_observations_bundle",
        table_name=_TABLE,
    )
    op.drop_table(_TABLE)
