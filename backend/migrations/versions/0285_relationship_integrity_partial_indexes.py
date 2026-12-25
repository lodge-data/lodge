"""Add lean partial indexes for relationship integrity audits.

Revision ID: 0285
Revises: 0284
Create Date: 2026-06-09
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision = "0285"
down_revision = "0284"
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.get_context().autocommit_block():
        op.create_index(
            "ix_rel_contrib_active_bound_integrity",
            "ontology_relationship_contributions",
            ["project_id", "tenant_id", "relationship_id"],
            postgresql_concurrently=True,
            postgresql_where=sa.text(
                "status = 'active' AND relationship_id IS NOT NULL"
            ),
            if_not_exists=True,
        )
        op.create_index(
            "ix_rel_contrib_active_unbound_integrity",
            "ontology_relationship_contributions",
            ["project_id", "tenant_id"],
            postgresql_concurrently=True,
            postgresql_where=sa.text(
                "status = 'active' AND relationship_id IS NULL"
            ),
            if_not_exists=True,
        )


def downgrade() -> None:
    with op.get_context().autocommit_block():
        op.drop_index(
            "ix_rel_contrib_active_unbound_integrity",
            table_name="ontology_relationship_contributions",
            postgresql_concurrently=True,
            if_exists=True,
        )
