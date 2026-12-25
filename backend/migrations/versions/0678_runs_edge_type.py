"""Seed the pipeline-to-step ``runs`` edge type.

Revision ID: 0678
Revises: 0677
"""

from __future__ import annotations

from alembic import op

revision = "0678"
down_revision = "0677"
branch_labels = None
depends_on = None

_EDGE_ID = "40b6b83f-4557-59e6-a594-557c1ac1b939"


def upgrade() -> None:
    op.execute(
        f"""
        INSERT INTO asset_edge_type_definitions
            (id, tenant_id, name, display_name, description, category, created_at, updated_at)
        VALUES
            ('{_EDGE_ID}', NULL, 'runs', 'Runs',
             'Upstream pipeline executed the downstream asset as one of its steps.',
             'system', now(), now())
        ON CONFLICT (tenant_id, name) DO UPDATE
        SET display_name = EXCLUDED.display_name,
            description = EXCLUDED.description,
            category = EXCLUDED.category,
            deprecated_at = NULL,
            updated_at = now()
        """
    )


def downgrade() -> None:
    op.execute(f"DELETE FROM asset_edge_type_definitions WHERE id = '{_EDGE_ID}'")
