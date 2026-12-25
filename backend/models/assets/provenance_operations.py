"""Canonical provenance write operations.

These rows are the mutation-side contract for lineage. ``asset_edges``
describe asset-to-asset relationships; provenance operations describe
the write transaction that changed a mutable asset and the current
coverage units produced by that write.
"""

from __future__ import annotations

import uuid
from typing import Any, Optional

from sqlalchemy import Column, ForeignKey, Index, Text
from sqlalchemy.dialects.postgresql import JSONB
from sqlmodel import Field, SQLModel

from backend.models.base import TenantMixin, TimestampMixin, UUIDMixin

ORIGIN_AI_CREATED = "ai_created"
ORIGIN_AI_ASSISTED_DERIVED = "ai_assisted_derived"
ORIGIN_HUMAN_AUTHORED = "human_authored"
ORIGIN_CONNECTOR_IMPORTED = "connector_imported"
ORIGIN_DETERMINISTIC_SYSTEM = "deterministic_system"
ORIGIN_LEGACY_UNATTRIBUTED = "legacy_unattributed"

AI_ORIGIN_CLASSES = frozenset({ORIGIN_AI_CREATED})
DOWNSTREAM_AI_ORIGIN_CLASSES = frozenset({ORIGIN_AI_ASSISTED_DERIVED})
KNOWN_NON_AI_ORIGIN_CLASSES = frozenset(
    {ORIGIN_HUMAN_AUTHORED, ORIGIN_CONNECTOR_IMPORTED, ORIGIN_DETERMINISTIC_SYSTEM}
)


class ProvenanceOperation(UUIDMixin, TimestampMixin, TenantMixin, SQLModel, table=True):
    __tablename__ = "asset_provenance_operations"

    project_id: uuid.UUID = Field(
        sa_column=Column(ForeignKey("projects.id", ondelete="CASCADE"), nullable=False, index=True)
    )
    project_branch_id: Optional[uuid.UUID] = Field(
        default=None,
        foreign_key="project_branches.id",
        index=True,
    )
    asset_kind: str = Field(max_length=64, index=True)
    asset_id: uuid.UUID = Field(index=True)
    operation_type: str = Field(max_length=64, index=True)
    origin_class: str = Field(max_length=64, index=True)
    emitter_kind: str = Field(default="system", max_length=32, index=True)
    actor_user_id: Optional[uuid.UUID] = Field(default=None, foreign_key="users.id", index=True)
    model_id: Optional[str] = Field(default=None, max_length=128, index=True)
    conversation_id: Optional[uuid.UUID] = Field(default=None, index=True)
    tool_name: Optional[str] = Field(default=None, max_length=128, index=True)
    run_id: Optional[uuid.UUID] = Field(default=None, index=True)
    source_refs: list[dict[str, Any]] = Field(
        default_factory=list,
        sa_column=Column(JSONB, nullable=False, server_default="[]"),
    )
    metadata_json: dict[str, Any] = Field(
        default_factory=dict,
        sa_column=Column(JSONB, nullable=False, server_default="{}"),
    )


class AssetUnitProvenance(UUIDMixin, TimestampMixin, TenantMixin, SQLModel, table=True):
    __tablename__ = "asset_unit_provenance"
    __table_args__ = (
        Index(
            "ux_asset_unit_provenance_current_key",
            "tenant_id",
            "project_branch_id",
            "asset_kind",
            "asset_id",
            "unit_key",
            unique=True,
            postgresql_nulls_not_distinct=True,
        ),
    )

    project_id: uuid.UUID = Field(
        sa_column=Column(ForeignKey("projects.id", ondelete="CASCADE"), nullable=False, index=True)
    )
    project_branch_id: Optional[uuid.UUID] = Field(
        default=None,
        foreign_key="project_branches.id",
        index=True,
    )
    asset_kind: str = Field(max_length=64, index=True)
    asset_id: uuid.UUID = Field(index=True)
    unit_key: str = Field(sa_column=Column(Text, nullable=False, index=True))
    locator: dict[str, Any] = Field(
        default_factory=dict,
        sa_column=Column(JSONB, nullable=False, server_default="{}"),
    )
    origin_class: str = Field(max_length=64, index=True)
    operation_id: uuid.UUID = Field(foreign_key="asset_provenance_operations.id", index=True)
    edge_id: Optional[uuid.UUID] = Field(default=None, foreign_key="asset_edges.id", index=True)
    source_asset_kind: Optional[str] = Field(default=None, max_length=64, index=True)
    source_asset_id: Optional[uuid.UUID] = Field(default=None, index=True)
    source_locator: Optional[dict[str, Any]] = Field(default=None, sa_column=Column(JSONB))
