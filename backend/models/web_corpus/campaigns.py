"""Campaign profiles for private web corpus classification."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any, Optional

from sqlalchemy import Column, ForeignKey, Index, Text, UniqueConstraint
from sqlalchemy.dialects.postgresql import JSONB
from sqlmodel import Field, SQLModel

from backend.models.base import ProjectBranchMixin, TenantMixin, TimestampMixin, UUIDMixin, utcnow


class WebCorpusCampaignProfile(
    UUIDMixin, TimestampMixin, TenantMixin, ProjectBranchMixin, SQLModel, table=True
):
    """Reusable, data-defined profile for a vertical corpus campaign."""

    __tablename__ = "web_corpus_campaign_profiles"
    __table_args__ = (
        UniqueConstraint(
            "corpus_id",
            "project_branch_id",
            "name",
            name="uq_web_corpus_campaign_profiles_corpus_name",
            postgresql_nulls_not_distinct=True,
        ),
        Index(
            "ix_web_corpus_campaign_profiles_project",
            "tenant_id",
            "project_id",
            "corpus_id",
        ),
        Index(
            "ix_web_corpus_campaign_profiles_corpus_status",
            "corpus_id",
            "status",
        ),
        Index(
            "ix_web_corpus_campaign_profiles_corpus_vertical",
            "corpus_id",
            "vertical",
        ),
    )

    corpus_id: uuid.UUID = Field(foreign_key="web_corpora.id", index=True)
    project_id: uuid.UUID = Field(
        sa_column=Column(ForeignKey("projects.id", ondelete="CASCADE"), index=True)
    )
    name: str = Field(max_length=256)
    description: Optional[str] = Field(default=None, sa_column=Column(Text))
    status: str = Field(default="active", max_length=32, index=True)
    vertical: str = Field(default="general", max_length=128, index=True)
    classifier_key: str = Field(
        default="web_corpus_page_classifier",
        max_length=128,
        index=True,
    )
    classifier_version: str = Field(default="profile_terms_v2", max_length=128, index=True)
    focus_terms_json: list[str] = Field(
        default_factory=list,
        sa_column=Column(JSONB, nullable=False, server_default="[]"),
    )
    negative_terms_json: list[str] = Field(
        default_factory=list,
        sa_column=Column(JSONB, nullable=False, server_default="[]"),
    )
    label_terms_json: dict[str, Any] = Field(
        default_factory=dict,
        sa_column=Column(JSONB, nullable=False, server_default="{}"),
    )
    thresholds_json: dict[str, Any] = Field(
        default_factory=dict,
        sa_column=Column(JSONB, nullable=False, server_default="{}"),
    )
    crawl_config_json: dict[str, Any] = Field(
        default_factory=dict,
        sa_column=Column(JSONB, nullable=False, server_default="{}"),
    )
    sync_config_json: dict[str, Any] = Field(
        default_factory=dict,
        sa_column=Column(JSONB, nullable=False, server_default="{}"),
    )
    profile_hash: str = Field(max_length=64, index=True)
    activated_at: Optional[datetime] = Field(default_factory=utcnow, index=True)
    metadata_json: dict[str, Any] = Field(
        default_factory=dict,
        sa_column=Column(JSONB, nullable=False, server_default="{}"),
    )


__all__ = ["WebCorpusCampaignProfile"]
