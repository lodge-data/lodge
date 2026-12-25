"""Declare cross-project identity relationships in the ontology."""

from alembic import op

from backend.migrations.lock_retry import execute_with_lock_retries

revision = "0929_cross_project_identity"
down_revision = "0928_marketplace_subscriptions"
branch_labels = None
depends_on = None


def upgrade() -> None:
    execute_with_lock_retries(
        op,
        [
            "ALTER TABLE relationship_type_definitions ADD COLUMN identifies_same_entity "
            "boolean NOT NULL DEFAULT false, ADD CONSTRAINT ck_relationship_identity_endpoints "
            "CHECK (NOT identifies_same_entity OR (from_type_project_id IS NULL AND "
            "to_type_project_id IS NOT NULL AND from_entity_type <> '*' AND to_entity_type <> '*'))"
        ],
    )


def downgrade() -> None:
    execute_with_lock_retries(
        op, ["ALTER TABLE relationship_type_definitions DROP COLUMN identifies_same_entity"]
    )
