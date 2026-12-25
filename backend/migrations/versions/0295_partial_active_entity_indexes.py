"""Use partial indexes for active entity read paths.

Revision ID: 0295
Revises: 0294
Create Date: 2026-06-09

Project-scale graph revision activation archives and restores entity read-model
rows in large batches. The broad active lookup indexes previously carried
``archived_at`` as a key column, so every activation had to rewrite those index
entries for rows moving between active and archived states. These read paths
only need active rows, so partial indexes keep the same filters while removing
archived rows from the hot structures.
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0295"
down_revision = "0294"
branch_labels = None
depends_on = None


_ACTIVE_TYPE = "ix_entities_project_tenant_active_type"
_SOURCE_ASSET = "ix_entities_project_tenant_source_asset"
_SOURCE_IDENTITY = "ix_entities_project_tenant_source_identity"
_SOURCE_SCOPE = "ix_entities_project_tenant_source_scope"
_ACTIVE_UPDATED = "ix_entities_project_tenant_active_updated"


def upgrade() -> None:
    with op.get_context().autocommit_block():
        op.create_index(
            _replacement_name(_ACTIVE_TYPE),
            "entities",
            ["project_id", "tenant_id", "entity_type"],
            postgresql_concurrently=True,
            postgresql_where=sa.text("archived_at IS NULL"),
            if_not_exists=True,
        )
        op.create_index(
            _replacement_name(_SOURCE_ASSET),
            "entities",
            ["project_id", "tenant_id", "source_asset_kind", "source_asset_id", "id"],
            postgresql_concurrently=True,
            postgresql_where=sa.text("archived_at IS NULL"),
            if_not_exists=True,
        )
        op.create_index(
            _replacement_name(_SOURCE_IDENTITY),
            "entities",
            [
                "project_id",
                "tenant_id",
                "entity_type",
                "source_asset_id",
                "source_mapping_id",
                "source_identity_key",
            ],
            postgresql_concurrently=True,
            postgresql_where=sa.text(
                "archived_at IS NULL AND source_identity_key IS NOT NULL"
            ),
            if_not_exists=True,
        )
        op.create_index(
            _replacement_name(_SOURCE_SCOPE),
            "entities",
            ["project_id", "tenant_id", "entity_type", "source_asset_id", "source_mapping_id"],
            postgresql_concurrently=True,
            postgresql_include=["source_identity_key"],
            postgresql_where=sa.text("archived_at IS NULL"),
            if_not_exists=True,
        )
        op.create_index(
            _replacement_name(_ACTIVE_UPDATED),
            "entities",
            ["project_id", "tenant_id", "updated_at"],
            postgresql_concurrently=True,
            postgresql_where=sa.text("archived_at IS NULL"),
            if_not_exists=True,
        )
        _swap_replacement_indexes(
            (
                _ACTIVE_TYPE,
                _SOURCE_ASSET,
                _SOURCE_IDENTITY,
                _SOURCE_SCOPE,
                _ACTIVE_UPDATED,
            )
        )


def downgrade() -> None:
    with op.get_context().autocommit_block():
        op.create_index(
            _replacement_name(_ACTIVE_TYPE),
            "entities",
            ["project_id", "tenant_id", "archived_at", "entity_type"],
            postgresql_concurrently=True,
            if_not_exists=True,
        )
        op.create_index(
            _replacement_name(_SOURCE_ASSET),
            "entities",
            [
                "project_id",
                "tenant_id",
                "source_asset_kind",
                "source_asset_id",
                "archived_at",
                "id",
            ],
            postgresql_concurrently=True,
            if_not_exists=True,
        )
        op.create_index(
            _replacement_name(_SOURCE_IDENTITY),
            "entities",
            [
                "project_id",
                "tenant_id",
                "entity_type",
                "source_asset_id",
                "source_mapping_id",
                "archived_at",
                "source_identity_key",
            ],
            postgresql_concurrently=True,
            postgresql_where=sa.text("source_identity_key IS NOT NULL"),
            if_not_exists=True,
        )
        op.create_index(
            _replacement_name(_SOURCE_SCOPE),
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
        op.create_index(
            _replacement_name(_ACTIVE_UPDATED),
            "entities",
            ["project_id", "tenant_id", "archived_at", "updated_at"],
            postgresql_concurrently=True,
            if_not_exists=True,
        )
        _swap_replacement_indexes(
            (
                _ACTIVE_UPDATED,
                _SOURCE_SCOPE,
                _SOURCE_IDENTITY,
                _SOURCE_ASSET,
                _ACTIVE_TYPE,
            )
        )


def _replacement_name(index_name: str) -> str:
    return f"{index_name}_tmp"


def _swap_replacement_indexes(index_names: tuple[str, ...]) -> None:
    for index_name in index_names:
        op.drop_index(
            index_name,
            table_name="entities",
            postgresql_concurrently=True,
            if_exists=True,
        )
        op.execute(
            sa.text(
                f"ALTER INDEX IF EXISTS {_replacement_name(index_name)} RENAME TO {index_name}"
            )
        )
