"""Track revision deactivation and index activation evidence preflight.

Revision ID: 0298
Revises: 0297
Create Date: 2026-06-10

Operators need an activation timeline: each revision was live from
``activated_at`` until ``deactivated_at``. Activation already stamps
``activated_at``; this records the matching deactivation instant when a
newer revision supersedes it.

Activation now also re-checks hard-identifier decision evidence on every
run, so the decisions lookup needs a partial index covering exactly that
predicate instead of post-filtering every decision in the run.
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0298"
down_revision = "0297"
branch_labels = None
depends_on = None

_DECISION_EVIDENCE_INDEX = "ix_entity_resolution_decision_run_hard_accepted"


def upgrade() -> None:
    op.add_column(
        "entity_graph_revisions",
        sa.Column("deactivated_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.create_index(
        _DECISION_EVIDENCE_INDEX,
        "entity_resolution_decisions",
        ["resolution_run_id", "status"],
        postgresql_where=sa.text(
            "source_kind = 'hard_identifier' "
            "AND winner_entity_id IS NOT NULL "
            "AND retired_entity_id IS NOT NULL"
        ),
    )


def downgrade() -> None:
    op.drop_index(_DECISION_EVIDENCE_INDEX, table_name="entity_resolution_decisions")
    op.drop_column("entity_graph_revisions", "deactivated_at")
