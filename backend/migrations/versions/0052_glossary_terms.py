"""create glossary_terms table

Revision ID: 0052
Revises: 0051
Create Date: 2026-04-18 21:00:00.000000

Hierarchical, optionally project-scoped business glossary. See
``backend/models/glossary_term.py`` for design rationale.
"""

from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0052"
down_revision: Union[str, None] = "0051"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def _has_table(name: str) -> bool:
    return sa.inspect(op.get_bind()).has_table(name)


def upgrade() -> None:
    if _has_table("glossary_terms"):
        return
    op.create_table(
        "glossary_terms",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("tenant_id", sa.Uuid(), nullable=True),
        sa.Column(
            "project_id",
            sa.Uuid(),
            sa.ForeignKey("projects.id"),
            nullable=True,
        ),
        sa.Column(
            "parent_id",
            sa.Uuid(),
            sa.ForeignKey("glossary_terms.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column("term", sa.String(length=256), nullable=False),
        sa.Column("definition", sa.String(length=8192), nullable=True),
        sa.Column(
            "owner_id",
            sa.Uuid(),
            sa.ForeignKey("users.id"),
            nullable=True,
        ),
        sa.Column(
            "status",
            sa.String(length=32),
            nullable=False,
            server_default="approved",
        ),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
    )
    op.create_index(
        "uq_glossary_term_scope",
        "glossary_terms",
        ["tenant_id", "project_id", "parent_id", "term"],
        unique=True,
        postgresql_nulls_not_distinct=True,
    )
    op.create_index(
        "ix_glossary_term_scope",
        "glossary_terms",
        ["tenant_id", "project_id"],
    )
    op.create_index(
        "ix_glossary_term_parent",
        "glossary_terms",
        ["parent_id"],
    )
    op.create_index(
        "ix_glossary_term_tenant_id",
        "glossary_terms",
        ["tenant_id"],
    )
    op.create_index(
        "ix_glossary_term_project_id",
        "glossary_terms",
        ["project_id"],
    )
    op.create_index(
        "ix_glossary_term_owner_id",
        "glossary_terms",
        ["owner_id"],
    )


def downgrade() -> None:
    op.drop_index("ix_glossary_term_owner_id", table_name="glossary_terms")
    op.drop_index("ix_glossary_term_project_id", table_name="glossary_terms")
    op.drop_index("ix_glossary_term_tenant_id", table_name="glossary_terms")
    op.drop_index("ix_glossary_term_parent", table_name="glossary_terms")
    op.drop_index("ix_glossary_term_scope", table_name="glossary_terms")
    op.drop_index("uq_glossary_term_scope", table_name="glossary_terms")
    op.drop_table("glossary_terms")
