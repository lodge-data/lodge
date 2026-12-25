"""Vocabulary decisions table + rebind projection state on raw observations.

- ``ontology_vocabulary_decisions``: append-only operator bind/dismiss/promote
  record with the resolver's candidates at decision time (the training set for
  a learned binder; observation rows churn on re-extraction so labels cannot
  live there).
- ``ontology_raw_observations`` gains projection state for the rebind sweep:
  ``projected_at`` / ``projection_outcome`` (categorical) /
  ``recovered_projection_run_id`` mark parked payloads that were re-projected
  into the graph without a new extraction.

Revision ID: 0344
Revises: 0343
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB, UUID

revision = "0344"
down_revision = "0343"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "ontology_vocabulary_decisions",
        sa.Column("id", UUID(as_uuid=True), primary_key=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("tenant_id", UUID(as_uuid=True), nullable=True),
        sa.Column(
            "project_id",
            UUID(as_uuid=True),
            sa.ForeignKey("projects.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("decision", sa.String(length=32), nullable=False),
        sa.Column("observation_kind", sa.String(length=64), nullable=False),
        sa.Column("surface_raw", sa.String(length=512), nullable=False),
        sa.Column("surface_normalized", sa.String(length=512), nullable=False),
        sa.Column("canonical_kind", sa.String(length=32), nullable=True),
        sa.Column("canonical_name", sa.String(length=128), nullable=True),
        sa.Column("observation_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("document_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column(
            "candidate_summary", JSONB(), nullable=False, server_default=sa.text("'[]'::jsonb")
        ),
        sa.Column(
            "sample_contexts", JSONB(), nullable=False, server_default=sa.text("'[]'::jsonb")
        ),
        sa.Column("extractor", JSONB(), nullable=False, server_default=sa.text("'{}'::jsonb")),
        sa.Column(
            "decided_by",
            UUID(as_uuid=True),
            sa.ForeignKey("users.id", ondelete="SET NULL"),
            nullable=True,
        ),
    )
    op.create_index(
        "ix_ontology_vocab_decisions_project_id",
        "ontology_vocabulary_decisions",
        ["project_id"],
    )
    op.create_index(
        "ix_ontology_vocab_decisions_project_kind",
        "ontology_vocabulary_decisions",
        ["project_id", "observation_kind", "surface_normalized"],
    )

    op.add_column(
        "ontology_raw_observations",
        sa.Column("projected_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.add_column(
        "ontology_raw_observations",
        sa.Column("projection_outcome", sa.String(length=32), nullable=True),
    )
    op.add_column(
        "ontology_raw_observations",
        sa.Column(
            "recovered_projection_run_id",
            UUID(as_uuid=True),
            sa.ForeignKey("ontology_projection_runs.id", ondelete="SET NULL"),
            nullable=True,
        ),
    )


def downgrade() -> None:
    op.drop_column("ontology_raw_observations", "recovered_projection_run_id")
    op.drop_column("ontology_raw_observations", "projection_outcome")
    op.drop_column("ontology_raw_observations", "projected_at")
    op.drop_table("ontology_vocabulary_decisions")
