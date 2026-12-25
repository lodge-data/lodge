"""Editable ontology projection policies."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any, Optional

from sqlalchemy import CheckConstraint, Column, ForeignKey, Index
from sqlalchemy.dialects.postgresql import JSONB
from sqlmodel import Field, SQLModel, UniqueConstraint

from backend.models.base import ProjectBranchMixin, TenantMixin, TimestampMixin, UUIDMixin


class OntologyProjectionPolicy(
    UUIDMixin, TimestampMixin, TenantMixin, ProjectBranchMixin, SQLModel, table=True
):
    """Resolved trigger policy for projecting one asset slice into ontology."""

    __tablename__ = "ontology_projection_policies"
    __table_args__ = (
        UniqueConstraint(
            "tenant_id",
            "project_id",
            "project_branch_id",
            "source_asset_kind",
            "source_asset_id",
            "target_asset_key",
            name="uq_ontology_projection_policy_scope",
            postgresql_nulls_not_distinct=True,
        ),
        CheckConstraint(
            "mode IN ("
            "'disabled',"
            "'immediate',"
            "'pipeline_deferred',"
            "'manual',"
            "'terminal_only',"
            "'explicit_checkpoint'"
            ")",
            name="ck_ontology_projection_policies_mode",
        ),
        Index(
            "ix_ontology_projection_policies_project_source",
            "tenant_id",
            "project_id",
            "source_asset_kind",
            "source_asset_id",
        ),
        Index(
            "ix_ontology_projection_policies_target",
            "tenant_id",
            "target_asset_key",
            "enabled",
        ),
    )

    project_id: Optional[uuid.UUID] = Field(
        default=None,
        sa_column=Column(ForeignKey("projects.id", ondelete="CASCADE"), nullable=True),
    )
    source_asset_kind: Optional[str] = Field(default=None, max_length=64)
    source_asset_id: Optional[uuid.UUID] = Field(default=None)
    target_asset_key: str = Field(default="tabular_ontology", max_length=128)
    enabled: bool = Field(default=True)
    mode: str = Field(default="immediate", max_length=32)
    checkpoint_asset_keys: list[str] = Field(
        default_factory=list,
        sa_column=Column(JSONB, nullable=False, server_default="[]"),
    )
    stage_order: list[str] = Field(
        default_factory=list,
        sa_column=Column(JSONB, nullable=False, server_default="[]"),
    )
    metadata_json: dict[str, Any] = Field(
        default_factory=dict,
        sa_column=Column(JSONB, nullable=False, server_default="{}"),
    )
    created_by: Optional[uuid.UUID] = Field(default=None, foreign_key="users.id")
    updated_by: Optional[uuid.UUID] = Field(default=None, foreign_key="users.id")


class OntologyProjectionPolicyRead(SQLModel):
    """Operator-facing projection policy payload."""

    model_config = {"from_attributes": True}

    id: uuid.UUID | None = None
    project_id: uuid.UUID | None
    source_asset_kind: str | None
    source_asset_id: uuid.UUID | None
    target_asset_key: str
    enabled: bool
    mode: str
    checkpoint_asset_keys: list[str]
    stage_order: list[str]
    metadata_json: dict[str, Any]
    created_at: datetime | None = None
    updated_at: datetime | None = None


class OntologyProjectionPolicyCreate(SQLModel):
    """Admin request payload for creating a projection policy."""

    project_id: uuid.UUID | None = None
    source_asset_kind: str | None = Field(default=None, max_length=64)
    source_asset_id: uuid.UUID | None = None
    target_asset_key: str = Field(default="tabular_ontology", max_length=128)
    enabled: bool = True
    mode: str = Field(default="immediate", max_length=32)
    checkpoint_asset_keys: list[str] = Field(default_factory=list)
    stage_order: list[str] = Field(default_factory=list)
    metadata_json: dict[str, Any] = Field(default_factory=dict)


class OntologyProjectionPolicyUpdate(SQLModel):
    """Admin request payload for editing a projection policy."""

    project_id: uuid.UUID | None = None
    source_asset_kind: str | None = Field(default=None, max_length=64)
    source_asset_id: uuid.UUID | None = None
    target_asset_key: str | None = Field(default=None, max_length=128)
    enabled: bool | None = None
    mode: str | None = Field(default=None, max_length=32)
    checkpoint_asset_keys: list[str] | None = None
    stage_order: list[str] | None = None
    metadata_json: dict[str, Any] | None = None


class OntologyProjectionPolicyEffectiveRead(SQLModel):
    """Resolved policy payload for an asset/projection target pair."""

    policy_id: str
    row_id: uuid.UUID | None = None
    project_id: uuid.UUID | None
    source_asset_kind: str
    source_asset_id: uuid.UUID
    target_asset_key: str
    mode: str
    dispatches_on_event: bool
    checkpoint_asset_keys: list[str]
    stage_order: list[str]


class OntologyProjectionPolicyList(SQLModel):
    """Paginated projection policy list response."""

    policies: list[OntologyProjectionPolicyRead]
    total: int
    truncated: bool


__all__ = [
    "OntologyProjectionPolicy",
    "OntologyProjectionPolicyCreate",
    "OntologyProjectionPolicyEffectiveRead",
    "OntologyProjectionPolicyList",
    "OntologyProjectionPolicyRead",
    "OntologyProjectionPolicyUpdate",
]
