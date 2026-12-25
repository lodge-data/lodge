"""add web corpus quality scores and document sync mapping

Revision ID: 0230
Revises: 0229
Create Date: 2026-05-30 18:10:00.000000
"""

from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0230"
down_revision: Union[str, None] = "0229"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def _timestamps() -> tuple[sa.Column, sa.Column]:
    return (
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
    )


def _uuid_pk() -> sa.Column:
    return sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True, nullable=False)


def _tenant_id() -> sa.Column:
    return sa.Column("tenant_id", postgresql.UUID(as_uuid=True), nullable=True)


def upgrade() -> None:
    op.add_column(
        "web_crawl_urls",
        sa.Column(
            "frontier_score",
            sa.Float(),
            server_default=sa.text("0.0"),
            nullable=False,
        ),
    )
    op.add_column("web_crawl_urls", sa.Column("quality_score", sa.Float(), nullable=True))
    op.create_index("ix_web_crawl_urls_frontier_score", "web_crawl_urls", ["frontier_score"])
    op.create_index("ix_web_crawl_urls_quality_score", "web_crawl_urls", ["quality_score"])
    op.drop_index("ix_web_crawl_urls_frontier", table_name="web_crawl_urls")
    op.create_index(
        "ix_web_crawl_urls_frontier",
        "web_crawl_urls",
        ["corpus_id", "status", "next_fetch_after", "frontier_score", "priority"],
    )

    op.add_column(
        "web_crawl_fetches",
        sa.Column("markdown_blob_key", sa.String(length=512), nullable=True),
    )
    op.add_column(
        "web_crawl_fetches",
        sa.Column("structured_blob_key", sa.String(length=512), nullable=True),
    )
    op.add_column("web_crawl_fetches", sa.Column("quality_score", sa.Float(), nullable=True))
    op.create_index(
        "ix_web_crawl_fetches_quality_score", "web_crawl_fetches", ["quality_score"]
    )

    op.create_table(
        "web_corpus_documents",
        _uuid_pk(),
        *_timestamps(),
        _tenant_id(),
        sa.Column("corpus_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("project_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("fetch_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("url_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("document_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("pipeline_run_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("status", sa.String(length=32), nullable=False),
        sa.Column("source_url", sa.String(length=4096), nullable=False),
        sa.Column("content_hash", sa.String(length=64), nullable=True),
        sa.Column("quality_score", sa.Float(), nullable=True),
        sa.Column("materialized_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("error_text", sa.Text(), nullable=True),
        sa.Column(
            "metadata_json",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'{}'::jsonb"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(["corpus_id"], ["web_corpora.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["document_id"], ["documents.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["fetch_id"], ["web_crawl_fetches.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["pipeline_run_id"], ["pipeline_runs.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["project_id"], ["projects.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["url_id"], ["web_crawl_urls.id"], ondelete="CASCADE"),
        sa.UniqueConstraint(
            "corpus_id",
            "fetch_id",
            name="uq_web_corpus_documents_corpus_fetch",
        ),
    )
    op.create_index(
        "ix_web_corpus_documents_corpus_content_hash",
        "web_corpus_documents",
        ["corpus_id", "content_hash"],
    )
    op.create_index("ix_web_corpus_documents_corpus_id", "web_corpus_documents", ["corpus_id"])
    op.create_index(
        "ix_web_corpus_documents_corpus_status",
        "web_corpus_documents",
        ["corpus_id", "status"],
    )
    op.create_index("ix_web_corpus_documents_document_id", "web_corpus_documents", ["document_id"])
    op.create_index("ix_web_corpus_documents_fetch_id", "web_corpus_documents", ["fetch_id"])
    op.create_index(
        "ix_web_corpus_documents_materialized_at",
        "web_corpus_documents",
        ["materialized_at"],
    )
    op.create_index(
        "ix_web_corpus_documents_pipeline_run_id",
        "web_corpus_documents",
        ["pipeline_run_id"],
    )
    op.create_index(
        "ix_web_corpus_documents_project",
        "web_corpus_documents",
        ["tenant_id", "project_id", "corpus_id"],
    )
    op.create_index("ix_web_corpus_documents_project_id", "web_corpus_documents", ["project_id"])
    op.create_index(
        "ix_web_corpus_documents_quality_score",
        "web_corpus_documents",
        ["quality_score"],
    )
    op.create_index("ix_web_corpus_documents_status", "web_corpus_documents", ["status"])
    op.create_index("ix_web_corpus_documents_tenant_id", "web_corpus_documents", ["tenant_id"])
    op.create_index("ix_web_corpus_documents_url_id", "web_corpus_documents", ["url_id"])


def downgrade() -> None:
    op.drop_table("web_corpus_documents")

    op.drop_index("ix_web_crawl_fetches_quality_score", table_name="web_crawl_fetches")
    op.drop_column("web_crawl_fetches", "quality_score")
    op.drop_column("web_crawl_fetches", "structured_blob_key")
    op.drop_column("web_crawl_fetches", "markdown_blob_key")

    op.drop_index("ix_web_crawl_urls_frontier", table_name="web_crawl_urls")
    op.create_index(
        "ix_web_crawl_urls_frontier",
        "web_crawl_urls",
        ["corpus_id", "status", "next_fetch_after", "priority"],
    )
    op.drop_index("ix_web_crawl_urls_quality_score", table_name="web_crawl_urls")
    op.drop_index("ix_web_crawl_urls_frontier_score", table_name="web_crawl_urls")
    op.drop_column("web_crawl_urls", "quality_score")
    op.drop_column("web_crawl_urls", "frontier_score")
