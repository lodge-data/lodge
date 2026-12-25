"""Index unstructured ontology authority and audit lookups.

Revision ID: 0290
Revises: 0289
Create Date: 2026-06-09
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0290"
down_revision = "0289"
branch_labels = None
depends_on = None


NORMALIZED_NAME_EXPR = (
    "(nullif(lower(regexp_replace(trim(canonical_name), '\\s+', ' ', 'g')), ''))"
)


def upgrade() -> None:
    op.create_index(
        "ix_entities_active_type_normalized_name",
        "entities",
        [
            "project_id",
            "tenant_id",
            "entity_type",
            sa.text(NORMALIZED_NAME_EXPR),
        ],
        unique=False,
        postgresql_where=sa.text("archived_at IS NULL"),
        postgresql_include=["id", "canonical_name", "source_asset_kind", "source_asset_id"],
        if_not_exists=True,
    )
    op.create_index(
        "ix_entities_document_duplicate_blocks",
        "entities",
        [
            "project_id",
            "tenant_id",
            "source_asset_id",
            "write_scope",
            "entity_type",
            sa.text("(lower(trim(canonical_name)))"),
        ],
        unique=False,
        postgresql_where=sa.text(
            "archived_at IS NULL "
            "AND source_asset_kind = 'document' "
            "AND source_asset_id IS NOT NULL "
            "AND write_scope IS NOT NULL"
        ),
        postgresql_include=["id", "created_at"],
        if_not_exists=True,
    )
    op.create_index(
        "ix_oec_document_projected_entity_audit",
        "ontology_entity_contributions",
        [
            "project_id",
            "tenant_id",
            "canonical_entity_id",
            "entity_type",
            sa.text("(lower(trim(entity_name)))"),
            "source_asset_id",
        ],
        unique=False,
        postgresql_where=sa.text(
            "source_asset_kind = 'document' "
            "AND status = 'projected' "
            "AND canonical_entity_id IS NOT NULL"
        ),
        postgresql_include=["id"],
        if_not_exists=True,
    )
    op.create_index(
        "ix_id_claims_active_contribution_audit",
        "entity_identifier_claims",
        ["project_id", "tenant_id", "ontology_entity_contribution_id"],
        unique=False,
        postgresql_where=sa.text(
            "revoked_at IS NULL AND ontology_entity_contribution_id IS NOT NULL"
        ),
        if_not_exists=True,
    )


def downgrade() -> None:
    op.drop_index(
        "ix_id_claims_active_contribution_audit",
        table_name="entity_identifier_claims",
        if_exists=True,
    )
    op.drop_index(
        "ix_oec_document_projected_entity_audit",
        table_name="ontology_entity_contributions",
        if_exists=True,
    )
    op.drop_index(
        "ix_entities_document_duplicate_blocks",
        table_name="entities",
        if_exists=True,
    )
    op.drop_index(
        "ix_entities_active_type_normalized_name",
        table_name="entities",
        if_exists=True,
    )
