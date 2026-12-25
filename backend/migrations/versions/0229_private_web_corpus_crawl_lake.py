"""add private web corpus crawl lake

Revision ID: 0229
Revises: 0228
Create Date: 2026-05-30 11:00:00.000000
"""

from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0229"
down_revision: Union[str, None] = "0228"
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


def _jsonb(default: str = "'{}'::jsonb") -> sa.Column:
    return sa.Column(
        "metadata_json",
        postgresql.JSONB(astext_type=sa.Text()),
        server_default=sa.text(default),
        nullable=False,
    )


def upgrade() -> None:
    op.create_table(
        "web_corpora",
        _uuid_pk(),
        *_timestamps(),
        _tenant_id(),
        sa.Column("archived_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("project_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("name", sa.String(length=256), nullable=False),
        sa.Column("description", sa.Text(), nullable=True),
        sa.Column("status", sa.String(length=32), nullable=False),
        sa.Column(
            "default_crawl_config",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'{}'::jsonb"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(["project_id"], ["projects.id"], ondelete="CASCADE"),
        sa.UniqueConstraint(
            "tenant_id",
            "project_id",
            "name",
            name="uq_web_corpora_scope_name",
            postgresql_nulls_not_distinct=True,
        ),
    )
    op.create_index("ix_web_corpora_archived_at", "web_corpora", ["archived_at"])
    op.create_index("ix_web_corpora_project_id", "web_corpora", ["project_id"])
    op.create_index("ix_web_corpora_status", "web_corpora", ["status"])
    op.create_index("ix_web_corpora_tenant_id", "web_corpora", ["tenant_id"])

    op.create_table(
        "web_corpus_seeds",
        _uuid_pk(),
        *_timestamps(),
        _tenant_id(),
        sa.Column("corpus_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("project_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("seed_url", sa.String(length=4096), nullable=False),
        sa.Column("seed_url_hash", sa.String(length=64), nullable=False),
        sa.Column("seed_kind", sa.String(length=32), nullable=False),
        sa.Column("status", sa.String(length=32), nullable=False),
        _jsonb(),
        sa.ForeignKeyConstraint(["corpus_id"], ["web_corpora.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["project_id"], ["projects.id"], ondelete="CASCADE"),
        sa.UniqueConstraint(
            "corpus_id",
            "seed_url_hash",
            name="uq_web_corpus_seeds_corpus_url_hash",
        ),
    )
    op.create_index("ix_web_corpus_seeds_corpus_id", "web_corpus_seeds", ["corpus_id"])
    op.create_index("ix_web_corpus_seeds_project_id", "web_corpus_seeds", ["project_id"])
    op.create_index(
        "ix_web_corpus_seeds_project",
        "web_corpus_seeds",
        ["tenant_id", "project_id", "corpus_id"],
    )
    op.create_index("ix_web_corpus_seeds_seed_url_hash", "web_corpus_seeds", ["seed_url_hash"])
    op.create_index("ix_web_corpus_seeds_status", "web_corpus_seeds", ["status"])
    op.create_index("ix_web_corpus_seeds_tenant_id", "web_corpus_seeds", ["tenant_id"])

    op.create_table(
        "web_crawl_runs",
        _uuid_pk(),
        *_timestamps(),
        _tenant_id(),
        sa.Column("corpus_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("project_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("status", sa.String(length=32), nullable=False),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("seed_count", sa.Integer(), nullable=False),
        sa.Column("queued_count", sa.Integer(), nullable=False),
        sa.Column("fetched_count", sa.Integer(), nullable=False),
        sa.Column("failed_count", sa.Integer(), nullable=False),
        sa.Column("skipped_count", sa.Integer(), nullable=False),
        sa.Column("discovered_count", sa.Integer(), nullable=False),
        sa.Column("max_pages", sa.Integer(), nullable=False),
        sa.Column("max_depth", sa.Integer(), nullable=True),
        sa.Column(
            "config_json",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'{}'::jsonb"),
            nullable=False,
        ),
        sa.Column("error_text", sa.Text(), nullable=True),
        sa.ForeignKeyConstraint(["corpus_id"], ["web_corpora.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["project_id"], ["projects.id"], ondelete="CASCADE"),
    )
    op.create_index(
        "ix_web_crawl_runs_corpus_started",
        "web_crawl_runs",
        ["corpus_id", "started_at"],
    )
    op.create_index("ix_web_crawl_runs_completed_at", "web_crawl_runs", ["completed_at"])
    op.create_index("ix_web_crawl_runs_corpus_id", "web_crawl_runs", ["corpus_id"])
    op.create_index("ix_web_crawl_runs_project_id", "web_crawl_runs", ["project_id"])
    op.create_index(
        "ix_web_crawl_runs_project_status",
        "web_crawl_runs",
        ["tenant_id", "project_id", "status"],
    )
    op.create_index("ix_web_crawl_runs_started_at", "web_crawl_runs", ["started_at"])
    op.create_index("ix_web_crawl_runs_status", "web_crawl_runs", ["status"])
    op.create_index("ix_web_crawl_runs_tenant_id", "web_crawl_runs", ["tenant_id"])

    op.create_table(
        "web_crawl_host_policies",
        _uuid_pk(),
        *_timestamps(),
        _tenant_id(),
        sa.Column("corpus_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("project_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("host", sa.String(length=512), nullable=False),
        sa.Column("robots_url", sa.String(length=4096), nullable=True),
        sa.Column("robots_blob_key", sa.String(length=512), nullable=True),
        sa.Column("robots_fetched_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("robots_status_code", sa.Integer(), nullable=True),
        sa.Column("allowed_by_default", sa.Boolean(), nullable=False),
        sa.Column("crawl_delay_seconds", sa.Float(), nullable=True),
        sa.Column("min_fetch_interval_seconds", sa.Float(), nullable=False),
        sa.Column("last_fetch_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("next_fetch_after", sa.DateTime(timezone=True), nullable=True),
        sa.Column("failure_count", sa.Integer(), nullable=False),
        _jsonb(),
        sa.ForeignKeyConstraint(["corpus_id"], ["web_corpora.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["project_id"], ["projects.id"], ondelete="CASCADE"),
        sa.UniqueConstraint(
            "corpus_id",
            "host",
            name="uq_web_crawl_host_policies_corpus_host",
        ),
    )
    op.create_index(
        "ix_web_crawl_host_policies_next_fetch",
        "web_crawl_host_policies",
        ["corpus_id", "next_fetch_after"],
    )
    op.create_index(
        "ix_web_crawl_host_policies_corpus_id",
        "web_crawl_host_policies",
        ["corpus_id"],
    )
    op.create_index("ix_web_crawl_host_policies_host", "web_crawl_host_policies", ["host"])
    op.create_index(
        "ix_web_crawl_host_policies_next_fetch_after",
        "web_crawl_host_policies",
        ["next_fetch_after"],
    )
    op.create_index(
        "ix_web_crawl_host_policies_project_id",
        "web_crawl_host_policies",
        ["project_id"],
    )
    op.create_index(
        "ix_web_crawl_host_policies_robots_fetched_at",
        "web_crawl_host_policies",
        ["robots_fetched_at"],
    )
    op.create_index(
        "ix_web_crawl_host_policies_tenant_id",
        "web_crawl_host_policies",
        ["tenant_id"],
    )

    op.create_table(
        "web_crawl_urls",
        _uuid_pk(),
        *_timestamps(),
        _tenant_id(),
        sa.Column("corpus_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("project_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("url", sa.String(length=4096), nullable=False),
        sa.Column("canonical_url", sa.String(length=4096), nullable=False),
        sa.Column("url_hash", sa.String(length=64), nullable=False),
        sa.Column("host", sa.String(length=512), nullable=False),
        sa.Column("depth", sa.Integer(), nullable=False),
        sa.Column("status", sa.String(length=32), nullable=False),
        sa.Column("priority", sa.Integer(), nullable=False),
        sa.Column("source_url_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("source_fetch_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("first_discovered_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("next_fetch_after", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_fetch_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_fetch_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("attempt_count", sa.Integer(), nullable=False),
        sa.Column("failure_count", sa.Integer(), nullable=False),
        sa.Column("last_status_code", sa.Integer(), nullable=True),
        sa.Column("content_hash", sa.String(length=64), nullable=True),
        sa.Column("last_error", sa.Text(), nullable=True),
        _jsonb(),
        sa.ForeignKeyConstraint(["corpus_id"], ["web_corpora.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["project_id"], ["projects.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["source_url_id"], ["web_crawl_urls.id"], ondelete="SET NULL"),
        sa.UniqueConstraint(
            "corpus_id",
            "url_hash",
            name="uq_web_crawl_urls_corpus_url_hash",
        ),
    )
    op.create_index("ix_web_crawl_urls_content_hash", "web_crawl_urls", ["content_hash"])
    op.create_index("ix_web_crawl_urls_corpus_id", "web_crawl_urls", ["corpus_id"])
    op.create_index("ix_web_crawl_urls_depth", "web_crawl_urls", ["depth"])
    op.create_index(
        "ix_web_crawl_urls_first_discovered_at",
        "web_crawl_urls",
        ["first_discovered_at"],
    )
    op.create_index(
        "ix_web_crawl_urls_frontier",
        "web_crawl_urls",
        ["corpus_id", "status", "next_fetch_after", "priority"],
    )
    op.create_index("ix_web_crawl_urls_host", "web_crawl_urls", ["host"])
    op.create_index(
        "ix_web_crawl_urls_host_status",
        "web_crawl_urls",
        ["corpus_id", "host", "status"],
    )
    op.create_index("ix_web_crawl_urls_last_fetch_at", "web_crawl_urls", ["last_fetch_at"])
    op.create_index("ix_web_crawl_urls_last_fetch_id", "web_crawl_urls", ["last_fetch_id"])
    op.create_index("ix_web_crawl_urls_next_fetch_after", "web_crawl_urls", ["next_fetch_after"])
    op.create_index("ix_web_crawl_urls_priority", "web_crawl_urls", ["priority"])
    op.create_index("ix_web_crawl_urls_project_id", "web_crawl_urls", ["project_id"])
    op.create_index(
        "ix_web_crawl_urls_project",
        "web_crawl_urls",
        ["tenant_id", "project_id", "corpus_id"],
    )
    op.create_index("ix_web_crawl_urls_source_fetch_id", "web_crawl_urls", ["source_fetch_id"])
    op.create_index("ix_web_crawl_urls_status", "web_crawl_urls", ["status"])
    op.create_index("ix_web_crawl_urls_tenant_id", "web_crawl_urls", ["tenant_id"])
    op.create_index("ix_web_crawl_urls_url_hash", "web_crawl_urls", ["url_hash"])

    op.create_table(
        "web_crawl_fetches",
        _uuid_pk(),
        *_timestamps(),
        _tenant_id(),
        sa.Column("corpus_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("project_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("run_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("url_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("requested_url", sa.String(length=4096), nullable=False),
        sa.Column("final_url", sa.String(length=4096), nullable=True),
        sa.Column("final_url_hash", sa.String(length=64), nullable=True),
        sa.Column("status", sa.String(length=32), nullable=False),
        sa.Column("status_code", sa.Integer(), nullable=True),
        sa.Column("reason", sa.String(length=256), nullable=True),
        sa.Column("fetched_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("duration_ms", sa.Integer(), nullable=False),
        sa.Column("content_type", sa.String(length=256), nullable=True),
        sa.Column("content_length", sa.Integer(), nullable=False),
        sa.Column("content_hash", sa.String(length=64), nullable=True),
        sa.Column("raw_blob_key", sa.String(length=512), nullable=True),
        sa.Column("text_blob_key", sa.String(length=512), nullable=True),
        sa.Column("title", sa.String(length=1024), nullable=True),
        sa.Column("extracted_text_chars", sa.Integer(), nullable=False),
        sa.Column("discovered_link_count", sa.Integer(), nullable=False),
        sa.Column("error_text", sa.Text(), nullable=True),
        sa.Column(
            "headers_json",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'{}'::jsonb"),
            nullable=False,
        ),
        _jsonb(),
        sa.ForeignKeyConstraint(["corpus_id"], ["web_corpora.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["project_id"], ["projects.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["run_id"], ["web_crawl_runs.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["url_id"], ["web_crawl_urls.id"], ondelete="CASCADE"),
    )
    op.create_index(
        "ix_web_crawl_fetches_corpus_content_hash",
        "web_crawl_fetches",
        ["corpus_id", "content_hash"],
    )
    op.create_index("ix_web_crawl_fetches_content_hash", "web_crawl_fetches", ["content_hash"])
    op.create_index("ix_web_crawl_fetches_corpus_id", "web_crawl_fetches", ["corpus_id"])
    op.create_index("ix_web_crawl_fetches_fetched_at", "web_crawl_fetches", ["fetched_at"])
    op.create_index("ix_web_crawl_fetches_final_url_hash", "web_crawl_fetches", ["final_url_hash"])
    op.create_index("ix_web_crawl_fetches_project_id", "web_crawl_fetches", ["project_id"])
    op.create_index("ix_web_crawl_fetches_run_id", "web_crawl_fetches", ["run_id"])
    op.create_index("ix_web_crawl_fetches_status", "web_crawl_fetches", ["status"])
    op.create_index("ix_web_crawl_fetches_status_code", "web_crawl_fetches", ["status_code"])
    op.create_index("ix_web_crawl_fetches_tenant_id", "web_crawl_fetches", ["tenant_id"])
    op.create_index(
        "ix_web_crawl_fetches_url_fetched",
        "web_crawl_fetches",
        ["url_id", "fetched_at"],
    )
    op.create_index("ix_web_crawl_fetches_url_id", "web_crawl_fetches", ["url_id"])

    op.create_table(
        "web_crawl_links",
        _uuid_pk(),
        *_timestamps(),
        _tenant_id(),
        sa.Column("corpus_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("project_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("from_url_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("from_fetch_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("to_url", sa.String(length=4096), nullable=False),
        sa.Column("normalized_to_url", sa.String(length=4096), nullable=False),
        sa.Column("to_url_hash", sa.String(length=64), nullable=False),
        sa.Column("link_kind", sa.String(length=32), nullable=False),
        sa.Column("anchor_text", sa.String(length=512), nullable=True),
        sa.Column("rel", sa.String(length=256), nullable=True),
        sa.Column("discovered_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["corpus_id"], ["web_corpora.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["from_fetch_id"], ["web_crawl_fetches.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["from_url_id"], ["web_crawl_urls.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["project_id"], ["projects.id"], ondelete="CASCADE"),
        sa.UniqueConstraint(
            "from_fetch_id",
            "to_url_hash",
            "link_kind",
            name="uq_web_crawl_links_fetch_to_kind",
        ),
    )
    op.create_index("ix_web_crawl_links_corpus_id", "web_crawl_links", ["corpus_id"])
    op.create_index("ix_web_crawl_links_discovered_at", "web_crawl_links", ["discovered_at"])
    op.create_index("ix_web_crawl_links_from_fetch_id", "web_crawl_links", ["from_fetch_id"])
    op.create_index("ix_web_crawl_links_from_url_id", "web_crawl_links", ["from_url_id"])
    op.create_index("ix_web_crawl_links_project_id", "web_crawl_links", ["project_id"])
    op.create_index("ix_web_crawl_links_tenant_id", "web_crawl_links", ["tenant_id"])
    op.create_index(
        "ix_web_crawl_links_to_hash",
        "web_crawl_links",
        ["corpus_id", "to_url_hash"],
    )
    op.create_index("ix_web_crawl_links_to_url_hash", "web_crawl_links", ["to_url_hash"])


def downgrade() -> None:
    op.drop_table("web_crawl_links")
    op.drop_table("web_crawl_fetches")
    op.drop_table("web_crawl_urls")
    op.drop_table("web_crawl_host_policies")
    op.drop_table("web_crawl_runs")
    op.drop_table("web_corpus_seeds")
    op.drop_table("web_corpora")
