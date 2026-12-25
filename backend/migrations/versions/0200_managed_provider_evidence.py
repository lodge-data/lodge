"""managed provider evidence

Revision ID: 0200
Revises: 0199
Create Date: 2026-05-18 10:00:00.000000

Adds a project-scoped evidence index for provider-result JSON documents created
by managed geocoding and web-enrichment transforms.
"""

from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0200"
down_revision: Union[str, None] = "0199"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "managed_provider_evidence",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("updated_at", sa.DateTime(), nullable=False),
        sa.Column("tenant_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("project_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("provider", sa.String(length=64), nullable=False),
        sa.Column("operation_kind", sa.String(length=64), nullable=False),
        sa.Column("query_hash", sa.String(length=64), nullable=False),
        sa.Column("config_hash", sa.String(length=64), nullable=False),
        sa.Column("status", sa.String(length=32), nullable=False),
        sa.Column("payload_hash", sa.String(length=64), nullable=False),
        sa.Column("document_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.CheckConstraint(
            "status IN ('ok','not_found')",
            name="ck_managed_provider_evidence_status",
        ),
        sa.ForeignKeyConstraint(["document_id"], ["documents.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["project_id"], ["projects.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "tenant_id",
            "project_id",
            "provider",
            "operation_kind",
            "query_hash",
            "config_hash",
            "status",
            "payload_hash",
            name="uq_managed_provider_evidence_payload",
            postgresql_nulls_not_distinct=True,
        ),
    )
    op.create_index(
        "ix_managed_provider_evidence_document",
        "managed_provider_evidence",
        ["document_id"],
        unique=False,
    )
    op.create_index(
        "ix_managed_provider_evidence_lookup",
        "managed_provider_evidence",
        [
            "tenant_id",
            "project_id",
            "provider",
            "operation_kind",
            "query_hash",
            "config_hash",
            "status",
        ],
        unique=False,
    )
    op.create_index(
        op.f("ix_managed_provider_evidence_project_id"),
        "managed_provider_evidence",
        ["project_id"],
        unique=False,
    )
    op.create_index(
        op.f("ix_managed_provider_evidence_tenant_id"),
        "managed_provider_evidence",
        ["tenant_id"],
        unique=False,
    )


def downgrade() -> None:
    op.drop_index(
        op.f("ix_managed_provider_evidence_tenant_id"),
        table_name="managed_provider_evidence",
    )
    op.drop_index(
        op.f("ix_managed_provider_evidence_project_id"),
        table_name="managed_provider_evidence",
    )
    op.drop_index(
        "ix_managed_provider_evidence_lookup",
        table_name="managed_provider_evidence",
    )
    op.drop_index(
        "ix_managed_provider_evidence_document",
        table_name="managed_provider_evidence",
    )
    op.drop_table("managed_provider_evidence")
