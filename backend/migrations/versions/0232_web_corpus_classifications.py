"""add web corpus page classifications

Revision ID: 0232
Revises: 0231
Create Date: 2026-05-31 10:15:00.000000
"""

from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0232"
down_revision: Union[str, None] = "0231"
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
        "web_corpus_classifications",
        _uuid_pk(),
        *_timestamps(),
        _tenant_id(),
        sa.Column("corpus_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("project_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("fetch_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("url_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("pipeline_run_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("classifier_key", sa.String(length=128), nullable=False),
        sa.Column("classifier_version", sa.String(length=128), nullable=False),
        sa.Column("vertical", sa.String(length=128), nullable=False),
        sa.Column("action", sa.String(length=64), nullable=False),
        sa.Column("confidence", sa.Float(), nullable=False),
        sa.Column("relevance_score", sa.Float(), nullable=False),
        sa.Column("document_score", sa.Float(), nullable=False),
        sa.Column("table_score", sa.Float(), nullable=False),
        sa.Column("noise_score", sa.Float(), nullable=False),
        sa.Column("quality_score", sa.Float(), nullable=True),
        sa.Column(
            "labels_json",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'[]'::jsonb"),
            nullable=False,
        ),
        sa.Column(
            "scores_json",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'{}'::jsonb"),
            nullable=False,
        ),
        sa.Column(
            "feature_json",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'{}'::jsonb"),
            nullable=False,
        ),
        sa.Column(
            "reasons_json",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'[]'::jsonb"),
            nullable=False,
        ),
        sa.Column("review_status", sa.String(length=32), nullable=False),
        sa.Column("sampled_for_review", sa.Boolean(), nullable=False),
        sa.Column("classified_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column(
            "metadata_json",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'{}'::jsonb"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(["corpus_id"], ["web_corpora.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["fetch_id"], ["web_crawl_fetches.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["pipeline_run_id"], ["pipeline_runs.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["project_id"], ["projects.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["url_id"], ["web_crawl_urls.id"], ondelete="CASCADE"),
        sa.UniqueConstraint(
            "corpus_id",
            "fetch_id",
            "classifier_key",
            "classifier_version",
            "vertical",
            name="uq_web_corpus_classifications_fetch_model_vertical",
        ),
    )
    for column in (
        "action",
        "classified_at",
        "classifier_key",
        "classifier_version",
        "confidence",
        "corpus_id",
        "document_score",
        "fetch_id",
        "noise_score",
        "pipeline_run_id",
        "project_id",
        "quality_score",
        "relevance_score",
        "review_status",
        "sampled_for_review",
        "table_score",
        "tenant_id",
        "url_id",
        "vertical",
    ):
        op.create_index(
            f"ix_web_corpus_classifications_{column}",
            "web_corpus_classifications",
            [column],
        )
    op.create_index(
        "ix_web_corpus_classifications_corpus_action",
        "web_corpus_classifications",
        ["corpus_id", "action"],
    )
    op.create_index(
        "ix_web_corpus_classifications_corpus_vertical",
        "web_corpus_classifications",
        ["corpus_id", "vertical"],
    )
    op.create_index(
        "ix_web_corpus_classifications_project",
        "web_corpus_classifications",
        ["tenant_id", "project_id", "corpus_id"],
    )


def downgrade() -> None:
    op.drop_table("web_corpus_classifications")
