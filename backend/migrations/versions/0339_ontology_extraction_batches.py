"""Foundry-style entity-extraction batch orchestration records.

One row per "run extraction over this corpus" job. The batch orchestrates the
per-document ``entities`` @asset (cross-document parallelism + progress +
pause/resume/cancel); persistence and learned resolution stay in the asset.

Every NOT NULL column carries a ``server_default`` so bulk/COPY writers and the
metadata-built test schema agree with the model's ``sa_column`` defaults.

Revision ID: 0339
Revises: 0338
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0339"
down_revision = "0338"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "ontology_extraction_batches",
        sa.Column(
            "id",
            postgresql.UUID(as_uuid=True),
            primary_key=True,
            server_default=sa.text("gen_random_uuid()"),
        ),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("tenant_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column(
            "project_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("projects.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "actor_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("users.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column("scope_kind", sa.String(length=32), nullable=False),
        sa.Column(
            "document_ids",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=False,
            server_default="[]",
        ),
        sa.Column(
            "config",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=False,
            server_default="{}",
        ),
        sa.Column(
            "status",
            sa.String(length=32),
            nullable=False,
            server_default="queued",
        ),
        sa.Column("total_documents", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("succeeded", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("failed", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("skipped", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("rate_limit_hits", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("last_error", sa.Text(), nullable=True),
        sa.Column("runner_token", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("heartbeat_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint(
            "status IN ('queued','running','paused','completed','cancelled','failed')",
            name="ck_ontology_extraction_batches_status",
        ),
    )
    op.create_index(
        "ix_ontology_extraction_batches_tenant_id",
        "ontology_extraction_batches",
        ["tenant_id"],
    )
    op.create_index(
        "ix_ontology_extraction_batches_project_id",
        "ontology_extraction_batches",
        ["project_id"],
    )
    op.create_index(
        "ix_ontology_extraction_batches_project_status",
        "ontology_extraction_batches",
        ["tenant_id", "project_id", "status"],
    )
    op.create_index(
        "ix_ontology_extraction_batches_status_created",
        "ontology_extraction_batches",
        ["tenant_id", "status", "created_at"],
    )

    # Resume ledger: one row per finished document, replacing the old
    # ``processed_document_ids`` JSONB array (which dropped failed docs on
    # resume and rewrote the whole array on every completion -> O(N^2) writes).
    op.create_table(
        "ontology_extraction_batch_documents",
        sa.Column(
            "id",
            postgresql.UUID(as_uuid=True),
            primary_key=True,
            server_default=sa.text("gen_random_uuid()"),
        ),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
        sa.Column("tenant_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column(
            "batch_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("ontology_extraction_batches.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("document_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("status", sa.String(length=32), nullable=False),
        sa.CheckConstraint(
            "status IN ('succeeded','failed','skipped')",
            name="ck_ontology_extraction_batch_documents_status",
        ),
        sa.UniqueConstraint(
            "batch_id",
            "document_id",
            name="uq_ontology_extraction_batch_documents_batch_doc",
        ),
    )
    op.create_index(
        "ix_ontology_extraction_batch_documents_tenant_id",
        "ontology_extraction_batch_documents",
        ["tenant_id"],
    )
    op.create_index(
        "ix_ontology_extraction_batch_documents_batch_id",
        "ontology_extraction_batch_documents",
        ["batch_id"],
    )
    op.create_index(
        "ix_ontology_extraction_batch_documents_batch_status",
        "ontology_extraction_batch_documents",
        ["batch_id", "status"],
    )


def downgrade() -> None:
    op.drop_table("ontology_extraction_batch_documents")
    op.drop_table("ontology_extraction_batches")
