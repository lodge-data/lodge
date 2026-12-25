"""Project-scoped provider evidence for managed transforms.

``ManagedProviderCache`` is intentionally tenant-scoped and stores normalized
payloads for reuse. Evidence is different: it must be project-scoped so output
cells can cite a durable asset without leaking a response from one project into
another. Each row here indexes a JSON ``Document`` that stores the provider
request/response envelope used by a managed geocoding or enrichment lookup.
"""

from __future__ import annotations

import uuid

from sqlalchemy import CheckConstraint, Column, ForeignKey, Index
from sqlmodel import Field, SQLModel, UniqueConstraint

from backend.models.base import ProjectBranchMixin, TenantMixin, TimestampMixin, UUIDMixin


class ManagedProviderEvidence(
    UUIDMixin, TimestampMixin, TenantMixin, ProjectBranchMixin, SQLModel, table=True
):
    """One project-local evidence document for a provider lookup payload."""

    __tablename__ = "managed_provider_evidence"
    __table_args__ = (
        CheckConstraint(
            "status IN ('ok','not_found')",
            name="ck_managed_provider_evidence_status",
        ),
        UniqueConstraint(
            "tenant_id",
            "project_id",
            "project_branch_id",
            "provider",
            "operation_kind",
            "query_hash",
            "config_hash",
            "status",
            "payload_hash",
            name="uq_managed_provider_evidence_payload",
            postgresql_nulls_not_distinct=True,
        ),
        Index(
            "ix_managed_provider_evidence_lookup",
            "tenant_id",
            "project_id",
            "provider",
            "operation_kind",
            "query_hash",
            "config_hash",
            "status",
        ),
        Index("ix_managed_provider_evidence_document", "document_id"),
    )

    project_id: uuid.UUID = Field(
        sa_column=Column(
            ForeignKey("projects.id", ondelete="CASCADE"),
            nullable=False,
            index=True,
        )
    )
    provider: str = Field(max_length=64)
    operation_kind: str = Field(max_length=64)
    query_hash: str = Field(max_length=64)
    config_hash: str = Field(max_length=64)
    status: str = Field(max_length=32)
    payload_hash: str = Field(max_length=64)
    document_id: uuid.UUID = Field(
        sa_column=Column(
            ForeignKey("documents.id", ondelete="CASCADE"),
            nullable=False,
            index=True,
        )
    )


__all__ = ["ManagedProviderEvidence"]
