"""Denormalized output counts + extraction-funnel integers on projection runs.

Nullable count columns are stamped at ``complete_projection_run`` (and
re-stamped after an output purge); NULL means "not stamped" and serializers
fall back to live counts, so no backfill or server_default is required. The
funnel integers persist the document-extraction pipeline funnel for lists and
project-level aggregates. The composite index backs keyset pagination on the
admin Runs surface (newest-first per project).

Revision ID: 0340
Revises: 0339
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0340"
down_revision = "0339"
branch_labels = None
depends_on = None

_TABLE = "ontology_projection_runs"
_KEYSET_INDEX = "ix_ontology_projection_runs_project_started_id"

_INT_COLUMNS = (
    # Output counts stamped at completion.
    "entity_count",
    "relationship_count",
    "entity_contribution_count",
    "relationship_contribution_count",
    "property_provenance_count",
    "entity_profile_count",
    # Extraction-funnel integers stamped from the run's funnel dict.
    "records_extracted",
    "records_parsed",
    "entities_bound",
    "entities_unbound",
    "relations_parsed",
    "edges_created",
)


def upgrade() -> None:
    for name in _INT_COLUMNS:
        op.add_column(_TABLE, sa.Column(name, sa.Integer(), nullable=True))
    op.add_column(
        _TABLE,
        sa.Column("proposal_counts", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
    )
    with op.get_context().autocommit_block():
        op.create_index(
            _KEYSET_INDEX,
            _TABLE,
            ["project_id", sa.text("started_at DESC"), sa.text("id DESC")],
            postgresql_concurrently=True,
            if_not_exists=True,
        )


def downgrade() -> None:
    with op.get_context().autocommit_block():
        op.drop_index(
            _KEYSET_INDEX,
            table_name=_TABLE,
            postgresql_concurrently=True,
            if_exists=True,
        )
    op.drop_column(_TABLE, "proposal_counts")
    for name in reversed(_INT_COLUMNS):
        op.drop_column(_TABLE, name)
