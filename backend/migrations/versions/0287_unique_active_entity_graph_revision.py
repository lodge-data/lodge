"""Enforce one active entity graph revision per project.

Revision ID: 0287
Revises: 0286
Create Date: 2026-06-08
"""

from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0287"
down_revision: Union[str, None] = "0286"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    _assert_no_duplicate_active_revisions()
    op.create_index(
        "uq_entity_graph_revision_one_active",
        "entity_graph_revisions",
        ["tenant_id", "project_id"],
        unique=True,
        postgresql_nulls_not_distinct=True,
        postgresql_where=sa.text("status = 'active'"),
    )


def downgrade() -> None:
    op.drop_index(
        "uq_entity_graph_revision_one_active",
        table_name="entity_graph_revisions",
        postgresql_where=sa.text("status = 'active'"),
    )


def _assert_no_duplicate_active_revisions() -> None:
    duplicates = (
        op.get_bind()
        .execute(
            sa.text(
                """
                SELECT
                    tenant_id,
                    project_id,
                    count(*)::bigint AS active_rows
                FROM entity_graph_revisions
                WHERE status = 'active'
                GROUP BY tenant_id, project_id
                HAVING count(*) > 1
                ORDER BY active_rows DESC, project_id ASC
                LIMIT 10
                """
            )
        )
        .mappings()
        .all()
    )
    if duplicates:
        details = ", ".join(
            f"project_id={row['project_id']} tenant_id={row['tenant_id']} "
            f"active_rows={row['active_rows']}"
            for row in duplicates
        )
        raise RuntimeError(
            "Cannot create uq_entity_graph_revision_one_active while duplicate "
            f"active entity graph revisions exist: {details}"
        )
