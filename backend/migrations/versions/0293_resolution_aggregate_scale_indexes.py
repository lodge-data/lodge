"""Index aggregate identity-resolution lookups.

Revision ID: 0293
Revises: 0292
Create Date: 2026-06-09
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0293"
down_revision = "0292"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_index(
        "ix_entities_active_non_document_authority",
        "entities",
        ["project_id", "tenant_id", "entity_type", "id"],
        unique=False,
        postgresql_where=sa.text(
            "archived_at IS NULL AND source_asset_kind IS DISTINCT FROM 'document'"
        ),
        if_not_exists=True,
    )
    op.create_index(
        "ix_entity_resolution_decision_protected_reject_pair",
        "entity_resolution_decisions",
        ["project_id", "tenant_id", "entity_type_name", "pair_key"],
        unique=False,
        postgresql_where=sa.text("status = 'rejected' AND protected IS TRUE"),
        if_not_exists=True,
    )
    op.create_index(
        "ix_id_claims_active_project_entity_namespace",
        "entity_identifier_claims",
        ["project_id", "tenant_id", "entity_id", "namespace_name", "entity_type_name"],
        unique=False,
        postgresql_where=sa.text("revoked_at IS NULL AND entity_id IS NOT NULL"),
        if_not_exists=True,
    )


def downgrade() -> None:
    op.drop_index(
        "ix_id_claims_active_project_entity_namespace",
        table_name="entity_identifier_claims",
        if_exists=True,
    )
    op.drop_index(
        "ix_entity_resolution_decision_protected_reject_pair",
        table_name="entity_resolution_decisions",
        if_exists=True,
    )
    op.drop_index(
        "ix_entities_active_non_document_authority",
        table_name="entities",
        if_exists=True,
    )
