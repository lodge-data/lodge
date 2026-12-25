"""Profile and proposal records used to design tabular ontology mappings."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Optional

from sqlalchemy import Column, ForeignKey, Index
from sqlalchemy.dialects.postgresql import JSONB
from sqlmodel import Field, SQLModel

from backend.models.base import TenantMixin, TimestampMixin, UUIDMixin, utcnow


class TabularOntologyProfile(UUIDMixin, TimestampMixin, TenantMixin, SQLModel, table=True):
    """Compact, auditable ontology profile for one DataTable snapshot."""

    __tablename__ = "tabular_ontology_profiles"
    __table_args__ = (
        Index("ix_tabular_ontology_profiles_project", "project_id"),
        Index("ix_tabular_ontology_profiles_datatable", "datatable_id", "captured_at"),
        Index("ix_tabular_ontology_profiles_tenant", "tenant_id"),
    )

    project_id: uuid.UUID = Field(
        sa_column=Column(ForeignKey("projects.id", ondelete="CASCADE"), nullable=False),
    )
    project_branch_id: Optional[uuid.UUID] = Field(
        default=None,
        sa_column=Column(
            ForeignKey("project_branches.id", ondelete="CASCADE"),
            nullable=True,
            index=True,
        ),
    )
    datatable_id: uuid.UUID = Field(
        sa_column=Column(ForeignKey("data_tables.id", ondelete="CASCADE"), nullable=False),
    )
    source_transaction_id: Optional[uuid.UUID] = Field(
        default=None,
        sa_column=Column(ForeignKey("data_table_transactions.id", ondelete="SET NULL")),
    )
    schema_fingerprint: str = Field(max_length=64, index=True)
    profile_fingerprint: str = Field(max_length=64, index=True)
    row_count: int = Field(default=0)
    column_profiles: list[dict] = Field(
        default_factory=list,
        sa_column=Column(JSONB, nullable=False, server_default="[]"),
    )
    candidate_keys: list[dict] = Field(
        default_factory=list,
        sa_column=Column(JSONB, nullable=False, server_default="[]"),
    )
    candidate_relationships: list[dict] = Field(
        default_factory=list,
        sa_column=Column(JSONB, nullable=False, server_default="[]"),
    )
    glossary_matches: list[dict] = Field(
        default_factory=list,
        sa_column=Column(JSONB, nullable=False, server_default="[]"),
    )
    warnings: list[str] = Field(
        default_factory=list,
        sa_column=Column(JSONB, nullable=False, server_default="[]"),
    )
    captured_at: datetime = Field(default_factory=utcnow, index=True)


class TabularOntologyProposal(UUIDMixin, TimestampMixin, TenantMixin, SQLModel, table=True):
    """Reviewable draft mapping generated from compact table profiles."""

    __tablename__ = "tabular_ontology_proposals"
    __table_args__ = (
        Index("ix_tabular_ontology_proposals_project", "project_id"),
        Index("ix_tabular_ontology_proposals_datatable", "datatable_id"),
        Index("ix_tabular_ontology_proposals_profile", "profile_id"),
        Index("ix_tabular_ontology_proposals_status", "status"),
    )

    project_id: uuid.UUID = Field(
        sa_column=Column(ForeignKey("projects.id", ondelete="CASCADE"), nullable=False),
    )
    project_branch_id: Optional[uuid.UUID] = Field(
        default=None,
        sa_column=Column(
            ForeignKey("project_branches.id", ondelete="CASCADE"),
            nullable=True,
            index=True,
        ),
    )
    datatable_id: uuid.UUID = Field(
        sa_column=Column(ForeignKey("data_tables.id", ondelete="CASCADE"), nullable=False),
    )
    profile_id: uuid.UUID = Field(
        sa_column=Column(
            ForeignKey("tabular_ontology_profiles.id", ondelete="CASCADE"),
            nullable=False,
        ),
    )
    status: str = Field(default="draft", max_length=32)
    title: str = Field(default="", max_length=256)
    proposal: dict = Field(default_factory=dict, sa_column=Column(JSONB, nullable=False))
    mapping_config: dict = Field(default_factory=dict, sa_column=Column(JSONB, nullable=False))
    confidence: float = Field(default=0.0)
    warnings: list[str] = Field(
        default_factory=list,
        sa_column=Column(JSONB, nullable=False, server_default="[]"),
    )
    created_by: Optional[uuid.UUID] = Field(default=None, foreign_key="users.id")


__all__ = ["TabularOntologyProfile", "TabularOntologyProposal"]
