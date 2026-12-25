"""Index accepted relationship-type endpoint reads.

Revision ID: 0562
Revises: 0561
"""

import sqlalchemy as sa
from alembic import op

revision = "0562"
down_revision = "0561"
branch_labels = None
depends_on = None


def _change(create: bool) -> None:
    for endpoint, opposite in (("from", "to"), ("to", "from")):
        name = f"ix_entity_relationships_project_tenant_type_{endpoint}_accepted"
        if create:
            op.create_index(
                name,
                "entity_relationships",
                ["project_id", "tenant_id", "relationship_type", f"{endpoint}_entity_id"],
                unique=False,
                postgresql_include=[
                    "id",
                    f"{opposite}_entity_id",
                    "updated_at",
                    "valid_from",
                    "valid_to",
                    "project_branch_id",
                ],
                postgresql_where=sa.text("review_status = 'accepted'"),
                postgresql_concurrently=True,
                if_not_exists=True,
            )
        else:
            op.drop_index(
                name,
                table_name="entity_relationships",
                postgresql_concurrently=True,
                if_exists=True,
            )


def upgrade() -> None:
    with op.get_context().autocommit_block():
        _change(True)


def downgrade() -> None:
    with op.get_context().autocommit_block():
        _change(False)
