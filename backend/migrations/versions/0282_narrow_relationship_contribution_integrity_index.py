"""Add narrow relationship contribution integrity index.

Revision ID: 0282
Revises: 0281
Create Date: 2026-06-07

Relationship contribution integrity audits only need active contribution
relationship ids. The broader support-summary covering index includes locator
JSONB payloads and can still force expensive heap reads or heavy index scans
for simple integrity counts at project scale.
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision = "0282"
down_revision = "0281"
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


def downgrade() -> None:
    with op.get_context().autocommit_block():
        op.drop_index(
            "ix_rel_contrib_active_bound_integrity",
            table_name="ontology_relationship_contributions",
            postgresql_concurrently=True,
            if_exists=True,
        )
