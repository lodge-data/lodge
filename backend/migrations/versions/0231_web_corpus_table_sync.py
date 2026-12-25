"""add web corpus datatable sync mapping

Revision ID: 0231
Revises: 0230
Create Date: 2026-05-31 00:20:00.000000
"""

from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0231"
down_revision: Union[str, None] = "0230"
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
    op.create_table(
        "web_corpus_data_tables",
        _uuid_pk(),
        *_timestamps(),
        _tenant_id(),
        sa.Column("corpus_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("project_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("fetch_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("url_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("datatable_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("document_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("pipeline_run_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("status", sa.String(length=32), nullable=False),
        sa.Column("source_url", sa.String(length=4096), nullable=False),
        sa.Column("table_index", sa.Integer(), nullable=False),
        sa.Column("table_key", sa.String(length=256), nullable=False),
        sa.Column("table_fingerprint", sa.String(length=64), nullable=False),
        sa.Column("row_count", sa.Integer(), nullable=False),
        sa.Column("column_count", sa.Integer(), nullable=False),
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
        sa.ForeignKeyConstraint(["datatable_id"], ["data_tables.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["document_id"], ["documents.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["fetch_id"], ["web_crawl_fetches.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["pipeline_run_id"], ["pipeline_runs.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["project_id"], ["projects.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["url_id"], ["web_crawl_urls.id"], ondelete="CASCADE"),
        sa.UniqueConstraint(
            "corpus_id",
            "fetch_id",
            "table_index",
            name="uq_web_corpus_data_tables_corpus_fetch_table",
        ),
    )
    op.create_index(
        "ix_web_corpus_data_tables_corpus_fingerprint",
        "web_corpus_data_tables",
        ["corpus_id", "table_fingerprint"],
    )
    op.create_index(
        "ix_web_corpus_data_tables_corpus_id",
        "web_corpus_data_tables",
        ["corpus_id"],
    )
    op.create_index(
        "ix_web_corpus_data_tables_corpus_status",
        "web_corpus_data_tables",
        ["corpus_id", "status"],
    )
    op.create_index(
        "ix_web_corpus_data_tables_datatable_id",
        "web_corpus_data_tables",
        ["datatable_id"],
    )
    op.create_index(
        "ix_web_corpus_data_tables_document_id",
        "web_corpus_data_tables",
        ["document_id"],
    )
    op.create_index(
        "ix_web_corpus_data_tables_fetch_id",
        "web_corpus_data_tables",
        ["fetch_id"],
    )
    op.create_index(
        "ix_web_corpus_data_tables_materialized_at",
        "web_corpus_data_tables",
        ["materialized_at"],
    )
    op.create_index(
        "ix_web_corpus_data_tables_pipeline_run_id",
        "web_corpus_data_tables",
        ["pipeline_run_id"],
    )
    op.create_index(
        "ix_web_corpus_data_tables_project",
        "web_corpus_data_tables",
        ["tenant_id", "project_id", "corpus_id"],
    )
    op.create_index(
        "ix_web_corpus_data_tables_project_id",
        "web_corpus_data_tables",
        ["project_id"],
    )
    op.create_index(
        "ix_web_corpus_data_tables_quality_score",
        "web_corpus_data_tables",
        ["quality_score"],
    )
    op.create_index(
        "ix_web_corpus_data_tables_status",
        "web_corpus_data_tables",
        ["status"],
    )
    op.create_index(
        "ix_web_corpus_data_tables_table_fingerprint",
        "web_corpus_data_tables",
        ["table_fingerprint"],
    )
    op.create_index(
        "ix_web_corpus_data_tables_table_index",
        "web_corpus_data_tables",
        ["table_index"],
    )
    op.create_index(
        "ix_web_corpus_data_tables_tenant_id",
        "web_corpus_data_tables",
        ["tenant_id"],
    )
    op.create_index(
        "ix_web_corpus_data_tables_url_id",
        "web_corpus_data_tables",
        ["url_id"],
    )


def downgrade() -> None:
    op.drop_table("web_corpus_data_tables")
