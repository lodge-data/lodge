"""Add tabular contribution lineage to identifier claims.

Revision ID: 0243
Revises: 0242
Create Date: 2026-06-01 17:30:00.000000
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0243"
down_revision = "0242"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "entity_identifier_claims",
        sa.Column("entity_tabular_contribution_id", postgresql.UUID(as_uuid=True), nullable=True),
    )
    op.create_foreign_key(
        "fk_entity_identifier_claims_tabular_contribution",
        "entity_identifier_claims",
        "entity_tabular_contributions",
        ["entity_tabular_contribution_id"],
        ["id"],
        ondelete="SET NULL",
    )
    op.execute(
        """
        UPDATE entity_identifier_claims claim
        SET entity_tabular_contribution_id =
            (claim.metadata_json ->> 'tabular_contribution_id')::uuid
        WHERE claim.entity_tabular_contribution_id IS NULL
          AND claim.metadata_json ? 'tabular_contribution_id'
          AND claim.metadata_json ->> 'tabular_contribution_id'
              ~* '^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$'
          AND EXISTS (
              SELECT 1
              FROM entity_tabular_contributions contribution
              WHERE contribution.id =
                  (claim.metadata_json ->> 'tabular_contribution_id')::uuid
          )
        """
    )
    op.create_index(
        "ix_entity_identifier_claims_tabular_contribution",
        "entity_identifier_claims",
        ["entity_tabular_contribution_id"],
    )


def downgrade() -> None:
    op.drop_index(
        "ix_entity_identifier_claims_tabular_contribution",
        table_name="entity_identifier_claims",
    )
    op.drop_constraint(
        "fk_entity_identifier_claims_tabular_contribution",
        "entity_identifier_claims",
        type_="foreignkey",
    )
    op.drop_column("entity_identifier_claims", "entity_tabular_contribution_id")
