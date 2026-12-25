"""Index entity source scopes for composite-key audits.

Revision ID: 0278
Revises: 0277
Create Date: 2026-06-07
"""

from __future__ import annotations

from alembic import op

revision = "0278"
down_revision = "0277"
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.get_context().autocommit_block():
        op.create_index(
            "ix_entities_project_tenant_source_scope",
            "entities",
            [
                "project_id",
                "tenant_id",
                "entity_type",
                "source_asset_id",
                "source_mapping_id",
                "archived_at",
            ],
            postgresql_concurrently=True,
            postgresql_include=["source_identity_key"],
            if_not_exists=True,
        )


def downgrade() -> None:
    with op.get_context().autocommit_block():
        op.drop_index(
            "ix_entities_project_tenant_source_scope",
            table_name="entities",
            postgresql_concurrently=True,
            if_exists=True,
        )
