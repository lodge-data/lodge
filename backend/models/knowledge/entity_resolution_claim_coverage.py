"""Durable invalidation state for exact identifier-claim coverage."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Optional

from sqlalchemy import BigInteger, Column, DateTime, ForeignKey, String, UniqueConstraint, text
from sqlalchemy.dialects.postgresql import UUID
from sqlmodel import Field, SQLModel

from backend.models.base import UUIDMixin, utcnow


class EntityResolutionClaimCoverageGeneration(SQLModel, table=True):
    """One append-only bump of a project's claim-coverage generation.

    Statement triggers on every claim-affecting table insert a row from a
    shared sequence; the project's current generation is its maximum. Rows
    are never updated, so a long transaction that bumped the generation
    holds no lock another writer waits on.
    """

    __tablename__ = "entity_resolution_claim_coverage_generations"

    project_id: uuid.UUID = Field(
        sa_column=Column(
            ForeignKey("projects.id", ondelete="CASCADE"),
            primary_key=True,
            nullable=False,
        )
    )
    generation: int = Field(
        sa_column=Column(BigInteger, primary_key=True, nullable=False),
    )
    updated_at: datetime = Field(
        default_factory=utcnow,
        sa_column=Column(DateTime(timezone=True), nullable=False, server_default=text("now()")),
    )


class EntityResolutionClaimCoverageCertificate(UUIDMixin, SQLModel, table=True):
    __tablename__ = "entity_resolution_claim_coverage_certificates"
    __table_args__ = (
        UniqueConstraint(
            "project_id",
            "project_branch_id",
            "tenant_id",
            "entity_type_name",
            "namespace_id",
            "namespace_name",
            name="uq_resolution_claim_coverage_certificate",
            postgresql_nulls_not_distinct=True,
        ),
    )

    project_id: uuid.UUID = Field(
        sa_column=Column(ForeignKey("projects.id", ondelete="CASCADE"), nullable=False)
    )
    project_branch_id: Optional[uuid.UUID] = Field(
        default=None,
        sa_column=Column(
            ForeignKey("project_branches.id", ondelete="CASCADE"),
            nullable=True,
        ),
    )
    tenant_id: Optional[uuid.UUID] = Field(
        default=None,
        sa_column=Column(UUID(as_uuid=True), nullable=True),
    )
    entity_type_name: str = Field(sa_column=Column(String(64), nullable=False))
    namespace_id: uuid.UUID = Field(
        sa_column=Column(
            ForeignKey("identity_namespaces.id", ondelete="CASCADE"),
            nullable=False,
        )
    )
    namespace_name: str = Field(sa_column=Column(String(255), nullable=False))
    generation: int = Field(sa_column=Column(BigInteger, nullable=False))
    claim_count: int = Field(sa_column=Column(BigInteger, nullable=False))
    entity_count: int = Field(sa_column=Column(BigInteger, nullable=False))
    certified_at: datetime = Field(
        default_factory=utcnow,
        sa_column=Column(DateTime(timezone=True), nullable=False, server_default=text("now()")),
    )


__all__ = [
    "EntityResolutionClaimCoverageCertificate",
    "EntityResolutionClaimCoverageGeneration",
]
