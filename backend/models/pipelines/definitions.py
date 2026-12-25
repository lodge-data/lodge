"""Managed pipeline definition table models."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any, Optional

from sqlalchemy import CheckConstraint, Column, DateTime, ForeignKey, Index, Text, text
from sqlalchemy.dialects.postgresql import JSONB
from sqlmodel import Field, SQLModel, UniqueConstraint

from backend.core.auth.api_key_origin import register_api_key_origin
from backend.models.base import (
    ArchiveMixin,
    ProjectBranchMixin,
    TenantMixin,
    TimestampMixin,
    UUIDMixin,
)


class ManagedPipelineDefinition(
    UUIDMixin,
    TimestampMixin,
    TenantMixin,
    ArchiveMixin,
    SQLModel,
    table=True,
):
    """Project-scoped managed DAG definition."""

    __tablename__ = "managed_pipeline_definitions"
    __table_args__ = (
        CheckConstraint(
            "workspace_kind IS NULL OR workspace_kind IN ('workflow_automation')",
            name="ck_managed_pipeline_definition_workspace_kind",
        ),
        Index(
            "uq_managed_pipeline_definition_project_name_active",
            "project_id",
            "name",
            "project_branch_id",
            unique=True,
            postgresql_where=text("archived_at IS NULL"),
            postgresql_nulls_not_distinct=True,
        ),
        Index("ix_managed_pipeline_definitions_project", "tenant_id", "project_id"),
        Index(
            "ix_managed_pipeline_definitions_output_folder_id",
            "output_folder_id",
            postgresql_where=text("output_folder_id IS NOT NULL"),
        ),
        Index(
            "ix_managed_pipeline_definitions_triggers_enabled",
            "tenant_id",
            "triggers_enabled",
        ),
    )

    project_id: uuid.UUID = Field(
        sa_column=Column(
            ForeignKey("projects.id", ondelete="CASCADE"),
            nullable=False,
            index=True,
        ),
    )
    project_branch_id: Optional[uuid.UUID] = Field(
        default=None,
        sa_column=Column(
            ForeignKey("project_branches.id", ondelete="CASCADE"),
            nullable=True,
            index=True,
        ),
    )
    name: str = Field(max_length=256)
    description: Optional[str] = Field(default=None, sa_column=Column(Text))
    # Whether automatic triggers (cron, interval, stream, webhook) may fire.
    # Manual runs are never gated by this. server_default mirrors migration
    # 0399 so non-ORM writers cannot violate NOT NULL.
    triggers_enabled: bool = Field(
        default=True,
        sa_column_kwargs={"nullable": False, "server_default": text("true")},
    )
    workspace_kind: Optional[str] = Field(default=None, max_length=64, index=True)
    owner_id: Optional[uuid.UUID] = Field(
        default=None,
        sa_column=Column(ForeignKey("users.id", ondelete="SET NULL"), nullable=True, index=True),
    )
    active_version: int = Field(default=1, sa_column_kwargs={"nullable": False})
    # The shared Library folder outputs land in; unset means beside the pipeline.
    output_folder_id: Optional[uuid.UUID] = Field(
        default=None,
        sa_column=Column(
            ForeignKey(
                "asset_folders.id",
                ondelete="SET NULL",
                name="fk_managed_pipeline_definitions_output_folder",
            ),
            nullable=True,
        ),
    )
    retry_policy: dict[str, Any] = Field(
        default_factory=dict,
        sa_column=Column(JSONB, nullable=False, server_default="{}"),
    )
    freshness_policy: dict[str, Any] = Field(
        default_factory=dict,
        sa_column=Column(JSONB, nullable=False, server_default="{}"),
    )
    test_scenarios: list[dict[str, Any]] = Field(
        default_factory=list,
        sa_column=Column(JSONB, nullable=False, server_default="[]"),
    )
    created_by: Optional[uuid.UUID] = Field(
        default=None,
        sa_column=Column(ForeignKey("users.id", ondelete="SET NULL"), nullable=True, index=True),
    )
    updated_by: Optional[uuid.UUID] = Field(
        default=None,
        sa_column=Column(ForeignKey("users.id", ondelete="SET NULL"), nullable=True, index=True),
    )
    # API keys this row's work traces back to; see backend/core/auth/api_key_origin.py.
    origin_api_key_ids: list[str] = Field(
        default_factory=list,
        sa_column=Column(JSONB, nullable=False, server_default=text("'[]'::jsonb")),
    )


register_api_key_origin(
    ManagedPipelineDefinition,
    content_columns=(
        "name",
        "description",
        "triggers_enabled",
        "owner_id",
        "active_version",
        "output_folder_id",
        "retry_policy",
        "test_scenarios",
    ),
)


class ManagedPipelineDefinitionVersion(
    UUIDMixin,
    TimestampMixin,
    TenantMixin,
    ProjectBranchMixin,
    SQLModel,
    table=True,
):
    """Immutable snapshot of one managed-pipeline definition version."""

    __tablename__ = "managed_pipeline_definition_versions"
    __table_args__ = (
        UniqueConstraint(
            "definition_id",
            "version",
            "project_branch_id",
            name="uq_managed_pipeline_definition_version",
            postgresql_nulls_not_distinct=True,
        ),
        Index("ix_managed_pipeline_definition_versions_definition", "definition_id", "version"),
    )

    definition_id: uuid.UUID = Field(
        sa_column=Column(
            ForeignKey("managed_pipeline_definitions.id", ondelete="CASCADE"),
            nullable=False,
            index=True,
        ),
    )
    project_id: uuid.UUID = Field(
        sa_column=Column(
            ForeignKey("projects.id", ondelete="CASCADE"),
            nullable=False,
            index=True,
        ),
    )
    version: int = Field(sa_column_kwargs={"nullable": False})
    graph_fingerprint: str = Field(max_length=64, index=True)
    snapshot: dict[str, Any] = Field(sa_column=Column(JSONB, nullable=False))
    created_by: Optional[uuid.UUID] = Field(
        default=None,
        sa_column=Column(ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
    )
    change_reason: str = Field(default="create", max_length=64)
    # API keys this row's work traces back to; see backend/core/auth/api_key_origin.py.
    origin_api_key_ids: list[str] = Field(
        default_factory=list,
        sa_column=Column(JSONB, nullable=False, server_default=text("'[]'::jsonb")),
    )


register_api_key_origin(ManagedPipelineDefinitionVersion)


class ManagedPipelineNode(
    UUIDMixin,
    TimestampMixin,
    TenantMixin,
    ProjectBranchMixin,
    SQLModel,
    table=True,
):
    """One typed node in the active pipeline definition graph."""

    __tablename__ = "managed_pipeline_nodes"
    __table_args__ = (
        UniqueConstraint(
            "definition_id",
            "node_key",
            "project_branch_id",
            name="uq_managed_pipeline_node_key",
            postgresql_nulls_not_distinct=True,
        ),
        CheckConstraint(
            "node_type IN ("
            "'connector_sync','datatable_materialization','transform_run','function_run',"
            "'ontology_query','model_predict',"
            "'agent_run','stream_analytics','geocode','web_enrich','quality_check',"
            "'notification','external_webhook','property_writeback','connector_write',"
            "'video_annotations','model_train'"
            ")",
            name="ck_managed_pipeline_node_type",
        ),
        Index("ix_managed_pipeline_nodes_definition", "definition_id"),
        Index("ix_managed_pipeline_nodes_type", "tenant_id", "node_type"),
    )

    definition_id: uuid.UUID = Field(
        sa_column=Column(
            ForeignKey("managed_pipeline_definitions.id", ondelete="CASCADE"),
            nullable=False,
            index=True,
        ),
    )
    project_id: uuid.UUID = Field(
        sa_column=Column(ForeignKey("projects.id", ondelete="CASCADE"), nullable=False, index=True),
    )
    node_key: str = Field(max_length=128)
    node_type: str = Field(max_length=64)
    display_name: str = Field(max_length=256)
    config: dict[str, Any] = Field(
        default_factory=dict,
        sa_column=Column(JSONB, nullable=False, server_default="{}"),
    )
    dependencies: list[dict[str, Any]] = Field(
        default_factory=list,
        sa_column=Column(JSONB, nullable=False, server_default="[]"),
    )
    position: dict[str, Any] = Field(
        default_factory=dict,
        sa_column=Column(JSONB, nullable=False, server_default="{}"),
    )
    enabled: bool = Field(default=True, sa_column_kwargs={"nullable": False})
    # API keys this row's work traces back to; see backend/core/auth/api_key_origin.py.
    origin_api_key_ids: list[str] = Field(
        default_factory=list,
        sa_column=Column(JSONB, nullable=False, server_default=text("'[]'::jsonb")),
    )


register_api_key_origin(
    ManagedPipelineNode,
    content_columns=(
        "node_type",
        "display_name",
        "config",
        "dependencies",
        "enabled",
    ),
)


class ManagedPipelineTrigger(
    UUIDMixin,
    TimestampMixin,
    TenantMixin,
    ProjectBranchMixin,
    SQLModel,
    table=True,
):
    """One trigger that can launch a managed-pipeline run."""

    __tablename__ = "managed_pipeline_triggers"
    __table_args__ = (
        UniqueConstraint(
            "definition_id",
            "trigger_key",
            "project_branch_id",
            name="uq_managed_pipeline_trigger_key",
            postgresql_nulls_not_distinct=True,
        ),
        CheckConstraint(
            "trigger_type IN ("
            "'manual','interval','cron','connector_completion',"
            "'upstream_materialization','webhook','stream','backfill',"
            "'connector_event'"
            ")",
            name="ck_managed_pipeline_trigger_type",
        ),
        Index("ix_managed_pipeline_triggers_definition", "definition_id"),
        Index("ix_managed_pipeline_triggers_next_fire", "enabled", "next_fire_at"),
    )

    definition_id: uuid.UUID = Field(
        sa_column=Column(
            ForeignKey("managed_pipeline_definitions.id", ondelete="CASCADE"),
            nullable=False,
            index=True,
        ),
    )
    project_id: uuid.UUID = Field(
        sa_column=Column(ForeignKey("projects.id", ondelete="CASCADE"), nullable=False, index=True),
    )
    trigger_key: str = Field(max_length=128)
    trigger_type: str = Field(max_length=64)
    display_name: str = Field(max_length=256)
    config: dict[str, Any] = Field(
        default_factory=dict,
        sa_column=Column(JSONB, nullable=False, server_default="{}"),
    )
    enabled: bool = Field(default=True, sa_column_kwargs={"nullable": False})
    last_fire_at: Optional[datetime] = Field(
        default=None,
        sa_column=Column(DateTime(timezone=True), nullable=True),
    )
    next_fire_at: Optional[datetime] = Field(
        default=None,
        sa_column=Column(DateTime(timezone=True), nullable=True, index=True),
    )
    # API keys this row's work traces back to; see backend/core/auth/api_key_origin.py.
    origin_api_key_ids: list[str] = Field(
        default_factory=list,
        sa_column=Column(JSONB, nullable=False, server_default=text("'[]'::jsonb")),
    )


register_api_key_origin(
    ManagedPipelineTrigger,
    content_columns=(
        "trigger_type",
        "config",
        "enabled",
    ),
)
