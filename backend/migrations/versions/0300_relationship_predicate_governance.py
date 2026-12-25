"""Predicate aliases and qualifier discriminators on relationship types.

``predicate_aliases`` lets governed types absorb open-vocabulary surface
predicates from extraction; ``qualifier_discriminators`` names the edge
properties whose values split edge identity (temporal episodes, roles).

Revision ID: 0300
Revises: 0299
"""

from alembic import op

revision = "0300"
down_revision = "0299"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        """
        ALTER TABLE relationship_type_definitions
        ADD COLUMN predicate_aliases JSONB NOT NULL DEFAULT '[]',
        ADD COLUMN qualifier_discriminators JSONB NOT NULL DEFAULT '[]'
        """
    )


def downgrade() -> None:
    op.execute(
        """
        ALTER TABLE relationship_type_definitions
        DROP COLUMN IF EXISTS predicate_aliases,
        DROP COLUMN IF EXISTS qualifier_discriminators
        """
    )
