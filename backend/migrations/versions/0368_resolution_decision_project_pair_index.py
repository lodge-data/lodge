"""Index resolution decisions for wildcard pair lookups.

Wildcard resolution batches probe known decisions by project and pair key. The
existing uniqueness index places ``entity_type_name`` before ``pair_key``, so a
wildcard query cannot seek by pair and repeatedly scans the multi-million-row
decision table.

Revision ID: 0368
Revises: 0367
"""

from __future__ import annotations

from alembic import op

revision = "0368"
down_revision = "0367"
branch_labels = None
depends_on = None

_INDEX = "ix_entity_resolution_decision_project_pair"


def upgrade() -> None:
    op.create_index(
        _INDEX,
        "entity_resolution_decisions",
        ["project_id", "pair_key", "tenant_id"],
    )


def downgrade() -> None:
    op.drop_index(_INDEX, table_name="entity_resolution_decisions")
