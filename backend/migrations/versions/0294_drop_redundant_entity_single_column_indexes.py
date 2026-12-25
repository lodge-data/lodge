"""Drop redundant entity single-column indexes.

Revision ID: 0294
Revises: 0293
Create Date: 2026-06-09

The project-scale ontology path is tenant/project scoped. Large entity
projections already use compound indexes beginning with project/tenant and
covering archived/type/source filters. Keeping the legacy single-column
indexes on project_id, tenant_id, entity_type, and archived_at adds write and
storage pressure without serving a distinct hot path.
"""

from __future__ import annotations

from alembic import op

revision = "0294"
down_revision = "0293"
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.get_context().autocommit_block():
        for index_name in (
            "ix_entities_archived_at",
            "ix_entities_entity_type",
            "ix_entities_project_id",
            "ix_entities_tenant_id",
        ):
            op.drop_index(
                index_name,
                table_name="entities",
                postgresql_concurrently=True,
                if_exists=True,
            )


def downgrade() -> None:
    with op.get_context().autocommit_block():
        op.create_index(
            "ix_entities_archived_at",
            "entities",
            ["archived_at"],
            postgresql_concurrently=True,
            if_not_exists=True,
        )
        op.create_index(
            "ix_entities_entity_type",
            "entities",
            ["entity_type"],
            postgresql_concurrently=True,
            if_not_exists=True,
        )
        op.create_index(
            "ix_entities_project_id",
            "entities",
            ["project_id"],
            postgresql_concurrently=True,
            if_not_exists=True,
        )
        op.create_index(
            "ix_entities_tenant_id",
            "entities",
            ["tenant_id"],
            postgresql_concurrently=True,
            if_not_exists=True,
        )
