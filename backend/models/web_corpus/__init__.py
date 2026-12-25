"""Private web corpus crawl-lake models.

The corpus asset is intentionally coarse grained: one addressable Lodge asset
represents a crawl collection, while page-scale crawl state lives in dedicated
frontier/fetch/link tables and raw bytes live in object storage.
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any, Optional

from sqlalchemy import Column, ForeignKey, Index, Text, UniqueConstraint
from sqlalchemy.dialects.postgresql import JSONB
from sqlmodel import Field, SQLModel

from backend.models.base import (
    ArchiveMixin,
    ProjectBranchMixin,
    TenantMixin,
    TimestampMixin,
    UUIDMixin,
    utcnow,
)


class WebCorpus(UUIDMixin, TimestampMixin, TenantMixin, ArchiveMixin, SQLModel, table=True):
    """A private crawl collection that can later publish vertical data packs."""

    __tablename__ = "web_corpora"
    __table_args__ = (
        UniqueConstraint(
            "tenant_id",
            "project_id",
            "name",
            "project_branch_id",
            name="uq_web_corpora_scope_name",
            postgresql_nulls_not_distinct=True,
        ),
    )

    project_id: uuid.UUID = Field(
        sa_column=Column(
            ForeignKey("projects.id", ondelete="CASCADE"),
            nullable=False,
            index=True,
        )
    )
    project_branch_id: Optional[uuid.UUID] = Field(
        default=None,
        foreign_key="project_branches.id",
        index=True,
    )
    name: str = Field(max_length=256)
    description: Optional[str] = Field(default=None, sa_column=Column(Text))
    status: str = Field(default="active", max_length=32, index=True)
    default_crawl_config: dict[str, Any] = Field(
        default_factory=dict,
        sa_column=Column(JSONB, nullable=False, server_default="{}"),
    )


class WebCorpusSeed(
    UUIDMixin, TimestampMixin, TenantMixin, ProjectBranchMixin, SQLModel, table=True
):
    """Operator-supplied starting point for corpus discovery."""

    __tablename__ = "web_corpus_seeds"
    __table_args__ = (
        UniqueConstraint(
            "corpus_id",
            "project_branch_id",
            "seed_url_hash",
            name="uq_web_corpus_seeds_corpus_url_hash",
            postgresql_nulls_not_distinct=True,
        ),
        Index("ix_web_corpus_seeds_project", "tenant_id", "project_id", "corpus_id"),
    )

    corpus_id: uuid.UUID = Field(foreign_key="web_corpora.id", index=True)
    project_id: uuid.UUID = Field(foreign_key="projects.id", index=True)
    seed_url: str = Field(max_length=4096)
    seed_url_hash: str = Field(max_length=64, index=True)
    seed_kind: str = Field(default="url", max_length=32)
    status: str = Field(default="active", max_length=32, index=True)
    metadata_json: dict[str, Any] = Field(
        default_factory=dict,
        sa_column=Column(JSONB, nullable=False, server_default="{}"),
    )


class WebCrawlRun(UUIDMixin, TimestampMixin, TenantMixin, ProjectBranchMixin, SQLModel, table=True):
    """One bounded crawl execution over a corpus frontier."""

    __tablename__ = "web_crawl_runs"
    __table_args__ = (
        Index("ix_web_crawl_runs_project_status", "tenant_id", "project_id", "status"),
        Index("ix_web_crawl_runs_corpus_started", "corpus_id", "started_at"),
    )

    corpus_id: uuid.UUID = Field(foreign_key="web_corpora.id", index=True)
    project_id: uuid.UUID = Field(foreign_key="projects.id", index=True)
    status: str = Field(default="running", max_length=32, index=True)
    started_at: datetime = Field(default_factory=utcnow, index=True)
    completed_at: Optional[datetime] = Field(default=None, index=True)
    seed_count: int = Field(default=0)
    queued_count: int = Field(default=0)
    fetched_count: int = Field(default=0)
    failed_count: int = Field(default=0)
    skipped_count: int = Field(default=0)
    discovered_count: int = Field(default=0)
    max_pages: int = Field(default=0)
    max_depth: Optional[int] = Field(default=None)
    config_json: dict[str, Any] = Field(
        default_factory=dict,
        sa_column=Column(JSONB, nullable=False, server_default="{}"),
    )
    error_text: Optional[str] = Field(default=None, sa_column=Column(Text))


class WebCrawlHostPolicy(
    UUIDMixin, TimestampMixin, TenantMixin, ProjectBranchMixin, SQLModel, table=True
):
    """Per-corpus host state for robots and politeness scheduling."""

    __tablename__ = "web_crawl_host_policies"
    __table_args__ = (
        UniqueConstraint(
            "corpus_id",
            "project_branch_id",
            "host",
            name="uq_web_crawl_host_policies_corpus_host",
            postgresql_nulls_not_distinct=True,
        ),
        Index("ix_web_crawl_host_policies_next_fetch", "corpus_id", "next_fetch_after"),
    )

    corpus_id: uuid.UUID = Field(foreign_key="web_corpora.id", index=True)
    project_id: uuid.UUID = Field(foreign_key="projects.id", index=True)
    host: str = Field(max_length=512, index=True)
    robots_url: Optional[str] = Field(default=None, max_length=4096)
    robots_blob_key: Optional[str] = Field(default=None, max_length=512)
    robots_fetched_at: Optional[datetime] = Field(default=None, index=True)
    robots_status_code: Optional[int] = Field(default=None)
    allowed_by_default: bool = Field(default=True)
    crawl_delay_seconds: Optional[float] = Field(default=None)
    min_fetch_interval_seconds: float = Field(default=0.0)
    last_fetch_at: Optional[datetime] = Field(default=None)
    next_fetch_after: Optional[datetime] = Field(default=None, index=True)
    failure_count: int = Field(default=0)
    metadata_json: dict[str, Any] = Field(
        default_factory=dict,
        sa_column=Column(JSONB, nullable=False, server_default="{}"),
    )


class WebCrawlUrl(UUIDMixin, TimestampMixin, TenantMixin, ProjectBranchMixin, SQLModel, table=True):
    """Deduplicated URL frontier row."""

    __tablename__ = "web_crawl_urls"
    __table_args__ = (
        UniqueConstraint(
            "corpus_id",
            "project_branch_id",
            "url_hash",
            name="uq_web_crawl_urls_corpus_url_hash",
            postgresql_nulls_not_distinct=True,
        ),
        Index(
            "ix_web_crawl_urls_frontier",
            "corpus_id",
            "status",
            "next_fetch_after",
            "frontier_score",
            "priority",
        ),
        Index("ix_web_crawl_urls_host_status", "corpus_id", "host", "status"),
        Index("ix_web_crawl_urls_project", "tenant_id", "project_id", "corpus_id"),
    )

    corpus_id: uuid.UUID = Field(foreign_key="web_corpora.id", index=True)
    project_id: uuid.UUID = Field(foreign_key="projects.id", index=True)
    url: str = Field(max_length=4096)
    canonical_url: str = Field(max_length=4096)
    url_hash: str = Field(max_length=64, index=True)
    host: str = Field(max_length=512, index=True)
    depth: int = Field(default=0, index=True)
    status: str = Field(default="queued", max_length=32, index=True)
    priority: int = Field(default=0, index=True)
    frontier_score: float = Field(default=0.0, index=True)
    quality_score: Optional[float] = Field(default=None, index=True)
    source_url_id: Optional[uuid.UUID] = Field(
        default=None,
        sa_column=Column(ForeignKey("web_crawl_urls.id", ondelete="SET NULL")),
    )
    source_fetch_id: Optional[uuid.UUID] = Field(default=None, index=True)
    first_discovered_at: datetime = Field(default_factory=utcnow, index=True)
    next_fetch_after: Optional[datetime] = Field(default=None, index=True)
    last_fetch_at: Optional[datetime] = Field(default=None, index=True)
    last_fetch_id: Optional[uuid.UUID] = Field(default=None, index=True)
    attempt_count: int = Field(default=0)
    failure_count: int = Field(default=0)
    last_status_code: Optional[int] = Field(default=None)
    content_hash: Optional[str] = Field(default=None, max_length=64, index=True)
    last_error: Optional[str] = Field(default=None, sa_column=Column(Text))
    metadata_json: dict[str, Any] = Field(
        default_factory=dict,
        sa_column=Column(JSONB, nullable=False, server_default="{}"),
    )


class WebCrawlFetch(
    UUIDMixin, TimestampMixin, TenantMixin, ProjectBranchMixin, SQLModel, table=True
):
    """Append-only fetch attempt and raw snapshot metadata."""

    __tablename__ = "web_crawl_fetches"
    __table_args__ = (
        Index("ix_web_crawl_fetches_url_fetched", "url_id", "fetched_at"),
        Index("ix_web_crawl_fetches_corpus_content_hash", "corpus_id", "content_hash"),
    )

    corpus_id: uuid.UUID = Field(foreign_key="web_corpora.id", index=True)
    project_id: uuid.UUID = Field(foreign_key="projects.id", index=True)
    run_id: uuid.UUID = Field(foreign_key="web_crawl_runs.id", index=True)
    url_id: uuid.UUID = Field(foreign_key="web_crawl_urls.id", index=True)
    requested_url: str = Field(max_length=4096)
    final_url: Optional[str] = Field(default=None, max_length=4096)
    final_url_hash: Optional[str] = Field(default=None, max_length=64, index=True)
    status: str = Field(default="success", max_length=32, index=True)
    status_code: Optional[int] = Field(default=None, index=True)
    reason: Optional[str] = Field(default=None, max_length=256)
    fetched_at: datetime = Field(default_factory=utcnow, index=True)
    duration_ms: int = Field(default=0)
    content_type: Optional[str] = Field(default=None, max_length=256)
    content_length: int = Field(default=0)
    content_hash: Optional[str] = Field(default=None, max_length=64, index=True)
    raw_blob_key: Optional[str] = Field(default=None, max_length=512)
    text_blob_key: Optional[str] = Field(default=None, max_length=512)
    markdown_blob_key: Optional[str] = Field(default=None, max_length=512)
    structured_blob_key: Optional[str] = Field(default=None, max_length=512)
    title: Optional[str] = Field(default=None, max_length=1024)
    extracted_text_chars: int = Field(default=0)
    quality_score: Optional[float] = Field(default=None, index=True)
    discovered_link_count: int = Field(default=0)
    error_text: Optional[str] = Field(default=None, sa_column=Column(Text))
    headers_json: dict[str, Any] = Field(
        default_factory=dict,
        sa_column=Column(JSONB, nullable=False, server_default="{}"),
    )
    metadata_json: dict[str, Any] = Field(
        default_factory=dict,
        sa_column=Column(JSONB, nullable=False, server_default="{}"),
    )


class WebCrawlLink(
    UUIDMixin, TimestampMixin, TenantMixin, ProjectBranchMixin, SQLModel, table=True
):
    """Observed link edge from one fetched page to another URL."""

    __tablename__ = "web_crawl_links"
    __table_args__ = (
        UniqueConstraint(
            "from_fetch_id",
            "project_branch_id",
            "to_url_hash",
            "link_kind",
            name="uq_web_crawl_links_fetch_to_kind",
            postgresql_nulls_not_distinct=True,
        ),
        Index("ix_web_crawl_links_to_hash", "corpus_id", "to_url_hash"),
    )

    corpus_id: uuid.UUID = Field(foreign_key="web_corpora.id", index=True)
    project_id: uuid.UUID = Field(foreign_key="projects.id", index=True)
    from_url_id: uuid.UUID = Field(foreign_key="web_crawl_urls.id", index=True)
    from_fetch_id: uuid.UUID = Field(foreign_key="web_crawl_fetches.id", index=True)
    to_url: str = Field(max_length=4096)
    normalized_to_url: str = Field(max_length=4096)
    to_url_hash: str = Field(max_length=64, index=True)
    link_kind: str = Field(default="anchor", max_length=32)
    anchor_text: Optional[str] = Field(default=None, max_length=512)
    rel: Optional[str] = Field(default=None, max_length=256)
    discovered_at: datetime = Field(default_factory=utcnow, index=True)


class WebCorpusDocument(
    UUIDMixin, TimestampMixin, TenantMixin, ProjectBranchMixin, SQLModel, table=True
):
    """Document asset materialized from one crawled web page snapshot."""

    __tablename__ = "web_corpus_documents"
    __table_args__ = (
        UniqueConstraint(
            "corpus_id",
            "project_branch_id",
            "fetch_id",
            name="uq_web_corpus_documents_corpus_fetch",
            postgresql_nulls_not_distinct=True,
        ),
        Index("ix_web_corpus_documents_project", "tenant_id", "project_id", "corpus_id"),
        Index("ix_web_corpus_documents_corpus_status", "corpus_id", "status"),
        Index("ix_web_corpus_documents_corpus_content_hash", "corpus_id", "content_hash"),
    )

    corpus_id: uuid.UUID = Field(foreign_key="web_corpora.id", index=True)
    project_id: uuid.UUID = Field(foreign_key="projects.id", index=True)
    fetch_id: uuid.UUID = Field(foreign_key="web_crawl_fetches.id", index=True)
    url_id: uuid.UUID = Field(foreign_key="web_crawl_urls.id", index=True)
    document_id: Optional[uuid.UUID] = Field(
        default=None,
        sa_column=Column(ForeignKey("documents.id", ondelete="SET NULL"), index=True),
    )
    pipeline_run_id: Optional[uuid.UUID] = Field(
        default=None,
        sa_column=Column(ForeignKey("pipeline_runs.id", ondelete="SET NULL"), index=True),
    )
    status: str = Field(default="materialized", max_length=32, index=True)
    source_url: str = Field(max_length=4096)
    content_hash: Optional[str] = Field(default=None, max_length=64, index=True)
    quality_score: Optional[float] = Field(default=None, index=True)
    materialized_at: Optional[datetime] = Field(default=None, index=True)
    error_text: Optional[str] = Field(default=None, sa_column=Column(Text))
    metadata_json: dict[str, Any] = Field(
        default_factory=dict,
        sa_column=Column(JSONB, nullable=False, server_default="{}"),
    )


class WebCorpusDataTable(
    UUIDMixin, TimestampMixin, TenantMixin, ProjectBranchMixin, SQLModel, table=True
):
    """DataTable asset materialized from one structured table on a fetched page."""

    __tablename__ = "web_corpus_data_tables"
    __table_args__ = (
        UniqueConstraint(
            "corpus_id",
            "project_branch_id",
            "fetch_id",
            "table_index",
            name="uq_web_corpus_data_tables_corpus_fetch_table",
            postgresql_nulls_not_distinct=True,
        ),
        Index("ix_web_corpus_data_tables_project", "tenant_id", "project_id", "corpus_id"),
        Index("ix_web_corpus_data_tables_corpus_status", "corpus_id", "status"),
        Index(
            "ix_web_corpus_data_tables_corpus_fingerprint",
            "corpus_id",
            "table_fingerprint",
        ),
    )

    corpus_id: uuid.UUID = Field(foreign_key="web_corpora.id", index=True)
    project_id: uuid.UUID = Field(foreign_key="projects.id", index=True)
    fetch_id: uuid.UUID = Field(foreign_key="web_crawl_fetches.id", index=True)
    url_id: uuid.UUID = Field(foreign_key="web_crawl_urls.id", index=True)
    datatable_id: Optional[uuid.UUID] = Field(
        default=None,
        sa_column=Column(ForeignKey("data_tables.id", ondelete="SET NULL"), index=True),
    )
    document_id: Optional[uuid.UUID] = Field(
        default=None,
        sa_column=Column(ForeignKey("documents.id", ondelete="SET NULL"), index=True),
    )
    pipeline_run_id: Optional[uuid.UUID] = Field(
        default=None,
        sa_column=Column(ForeignKey("pipeline_runs.id", ondelete="SET NULL"), index=True),
    )
    status: str = Field(default="materialized", max_length=32, index=True)
    source_url: str = Field(max_length=4096)
    table_index: int = Field(default=0, index=True)
    table_key: str = Field(max_length=256)
    table_fingerprint: str = Field(max_length=64, index=True)
    row_count: int = Field(default=0)
    column_count: int = Field(default=0)
    quality_score: Optional[float] = Field(default=None, index=True)
    materialized_at: Optional[datetime] = Field(default=None, index=True)
    error_text: Optional[str] = Field(default=None, sa_column=Column(Text))
    metadata_json: dict[str, Any] = Field(
        default_factory=dict,
        sa_column=Column(JSONB, nullable=False, server_default="{}"),
    )


class WebCorpusClassification(
    UUIDMixin, TimestampMixin, TenantMixin, ProjectBranchMixin, SQLModel, table=True
):
    """Classifier decision for one fetched page in a vertical campaign."""

    __tablename__ = "web_corpus_classifications"
    __table_args__ = (
        UniqueConstraint(
            "corpus_id",
            "project_branch_id",
            "fetch_id",
            "classifier_key",
            "classifier_version",
            "vertical",
            name="uq_web_corpus_classifications_fetch_model_vertical",
            postgresql_nulls_not_distinct=True,
        ),
        Index("ix_web_corpus_classifications_project", "tenant_id", "project_id", "corpus_id"),
        Index("ix_web_corpus_classifications_corpus_action", "corpus_id", "action"),
        Index("ix_web_corpus_classifications_corpus_vertical", "corpus_id", "vertical"),
    )

    corpus_id: uuid.UUID = Field(foreign_key="web_corpora.id", index=True)
    project_id: uuid.UUID = Field(foreign_key="projects.id", index=True)
    fetch_id: uuid.UUID = Field(foreign_key="web_crawl_fetches.id", index=True)
    url_id: uuid.UUID = Field(foreign_key="web_crawl_urls.id", index=True)
    pipeline_run_id: Optional[uuid.UUID] = Field(
        default=None,
        sa_column=Column(ForeignKey("pipeline_runs.id", ondelete="SET NULL"), index=True),
    )
    classifier_key: str = Field(max_length=128, index=True)
    classifier_version: str = Field(max_length=128, index=True)
    vertical: str = Field(max_length=128, index=True)
    action: str = Field(max_length=64, index=True)
    confidence: float = Field(default=0.0, index=True)
    relevance_score: float = Field(default=0.0, index=True)
    document_score: float = Field(default=0.0, index=True)
    table_score: float = Field(default=0.0, index=True)
    noise_score: float = Field(default=0.0, index=True)
    quality_score: Optional[float] = Field(default=None, index=True)
    labels_json: list[str] = Field(
        default_factory=list,
        sa_column=Column(JSONB, nullable=False, server_default="[]"),
    )
    scores_json: dict[str, Any] = Field(
        default_factory=dict,
        sa_column=Column(JSONB, nullable=False, server_default="{}"),
    )
    feature_json: dict[str, Any] = Field(
        default_factory=dict,
        sa_column=Column(JSONB, nullable=False, server_default="{}"),
    )
    reasons_json: list[str] = Field(
        default_factory=list,
        sa_column=Column(JSONB, nullable=False, server_default="[]"),
    )
    review_status: str = Field(default="unreviewed", max_length=32, index=True)
    sampled_for_review: bool = Field(default=False, index=True)
    reviewed_action: Optional[str] = Field(default=None, max_length=64, index=True)
    reviewed_labels_json: list[str] = Field(
        default_factory=list,
        sa_column=Column(JSONB, nullable=False, server_default="[]"),
    )
    reviewed_at: Optional[datetime] = Field(default=None, index=True)
    review_notes: Optional[str] = Field(default=None, sa_column=Column(Text))
    classified_at: datetime = Field(default_factory=utcnow, index=True)
    metadata_json: dict[str, Any] = Field(
        default_factory=dict,
        sa_column=Column(JSONB, nullable=False, server_default="{}"),
    )


__all__ = [
    "WebCorpus",
    "WebCorpusClassification",
    "WebCorpusDataTable",
    "WebCorpusDocument",
    "WebCorpusSeed",
    "WebCrawlFetch",
    "WebCrawlHostPolicy",
    "WebCrawlLink",
    "WebCrawlRun",
    "WebCrawlUrl",
]
