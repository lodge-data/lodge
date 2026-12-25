"""Seed the durable source-unit to entity edge type.

Revision ID: 0445
Revises: 0444
"""

from __future__ import annotations

from alembic import op

revision = "0445"
down_revision = "0444"
branch_labels = None
depends_on = None

_EDGE_ID = "60a410bf-8b91-5a4a-a676-2a1183fc44ea"


def upgrade() -> None:
    op.execute(
        f"""
        INSERT INTO asset_edge_type_definitions
            (id, tenant_id, name, display_name, description, category, created_at, updated_at)
        VALUES
            ('{_EDGE_ID}', NULL, 'describes', 'Describes',
             'A durable source asset or precise source unit is about the downstream entity.',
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
