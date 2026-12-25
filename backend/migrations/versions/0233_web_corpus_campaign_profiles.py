"""add web corpus campaign profiles

Revision ID: 0233
Revises: 0232
Create Date: 2026-05-31 11:20:00.000000
"""

from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0233"
down_revision: Union[str, None] = "0232"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def _timestamps() -> tuple[sa.Column, sa.Column]:
    return (
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
    )


def _uuid_pk() -> sa.Column:
    return sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True, nullable=False)


def upgrade() -> None:
    op.create_table(
        "web_corpus_campaign_profiles",
        _uuid_pk(),
        *_timestamps(),
        sa.Column("tenant_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("corpus_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("project_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("name", sa.String(length=256), nullable=False),
        sa.Column("description", sa.Text(), nullable=True),
        sa.Column("status", sa.String(length=32), nullable=False),
        sa.Column("vertical", sa.String(length=128), nullable=False),
        sa.Column("classifier_key", sa.String(length=128), nullable=False),
        sa.Column("classifier_version", sa.String(length=128), nullable=False),
        sa.Column(
            "focus_terms_json",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'[]'::jsonb"),
            nullable=False,
        ),
        sa.Column(
            "negative_terms_json",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'[]'::jsonb"),
            nullable=False,
        ),
        sa.Column(
            "label_terms_json",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'{}'::jsonb"),
            nullable=False,
        ),
        sa.Column(
            "thresholds_json",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'{}'::jsonb"),
            nullable=False,
        ),
        sa.Column(
            "crawl_config_json",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'{}'::jsonb"),
            nullable=False,
        ),
        sa.Column(
            "sync_config_json",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'{}'::jsonb"),
            nullable=False,
        ),
        sa.Column("profile_hash", sa.String(length=64), nullable=False),
        sa.Column("activated_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "metadata_json",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'{}'::jsonb"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(["corpus_id"], ["web_corpora.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["project_id"], ["projects.id"], ondelete="CASCADE"),
        sa.UniqueConstraint(
            "corpus_id",
            "name",
            name="uq_web_corpus_campaign_profiles_corpus_name",
        ),
    )
    for column in (
        "activated_at",
        "classifier_key",
        "classifier_version",
        "corpus_id",
        "profile_hash",
        "project_id",
        "status",
        "tenant_id",
        "vertical",
    ):
        op.create_index(
            f"ix_web_corpus_campaign_profiles_{column}",
            "web_corpus_campaign_profiles",
            [column],
        )
    op.create_index(
        "ix_web_corpus_campaign_profiles_corpus_status",
        "web_corpus_campaign_profiles",
        ["corpus_id", "status"],
    )
    op.create_index(
        "ix_web_corpus_campaign_profiles_corpus_vertical",
        "web_corpus_campaign_profiles",
        ["corpus_id", "vertical"],
    )
    op.create_index(
        "ix_web_corpus_campaign_profiles_project",
        "web_corpus_campaign_profiles",
        ["tenant_id", "project_id", "corpus_id"],
    )


def downgrade() -> None:
    op.drop_table("web_corpus_campaign_profiles")
