"""Network mapping model: binds DataTables to the generic network workspace.

A `NetworkMapping` row tells the network workspace how to turn an arbitrary
user-uploaded CSV/Excel DataTable into a node/edge graph: which column holds
the node id, which columns join node->edge, which columns drive the filter
catalog, etc. This decouples the network workspace from per-dataset code.
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Literal, Optional

from pydantic import field_validator
from sqlalchemy import Column, Index, text
from sqlalchemy.dialects.postgresql import JSONB
from sqlmodel import Field, SQLModel

from backend.models.base import ArchiveMixin, TenantMixin, TimestampMixin, UUIDMixin

NetworkFilterType = Literal["multi", "range", "daterange"]


def _trim_or_none(value: Optional[str]) -> Optional[str]:
    if value is None:
        return None
    trimmed = value.strip()
    return trimmed or None


def _trim_required(value: str, label: str) -> str:
    trimmed = value.strip()
    if not trimmed:
        raise ValueError(f"{label} must not be empty")
    return trimmed


class NetworkMapping(UUIDMixin, TimestampMixin, TenantMixin, ArchiveMixin, SQLModel, table=True):
    """Binds a pair of DataTables to the generic network workspace."""

    __tablename__ = "network_mappings"
    __table_args__ = (
        Index(
            "uq_network_mappings_source_transform_id",
            "source_transform_id",
            "project_branch_id",
            unique=True,
            postgresql_nulls_not_distinct=True,
            postgresql_where=text("source_transform_id IS NOT NULL"),
            sqlite_where=text("source_transform_id IS NOT NULL"),
        ),
    )

    project_id: uuid.UUID = Field(
        foreign_key="projects.id",
        index=True,
        sa_column_kwargs={"nullable": False},
    )
    project_branch_id: Optional[uuid.UUID] = Field(
        default=None,
        foreign_key="project_branches.id",
        index=True,
    )
    source_transform_id: Optional[uuid.UUID] = Field(
        default=None,
        foreign_key="transforms.id",
        index=True,
    )
    display_name: str = Field(max_length=256)
    node_table_id: uuid.UUID = Field(foreign_key="data_tables.id")
    edge_table_id: Optional[uuid.UUID] = Field(default=None, foreign_key="data_tables.id")
    node_id_col: str = Field(max_length=128)
    node_label_col: Optional[str] = Field(default=None, max_length=128)
    edge_source_col: str = Field(max_length=128)
    edge_target_col: str = Field(max_length=128)
    edge_weight_col: Optional[str] = Field(default=None, max_length=128)
    color_by_col: Optional[str] = Field(default=None, max_length=128)
    size_by_col: Optional[str] = Field(default=None, max_length=128)
    shape_by_col: Optional[str] = Field(default=None, max_length=128)
    filters: list[dict] = Field(
        default_factory=list,
        sa_column=Column(JSONB, nullable=False, server_default="[]"),
    )


class NetworkFilterSpec(SQLModel):
    """One filter entry in the mapping's filter catalog."""

    col: str = Field(min_length=1, max_length=128)
    type: NetworkFilterType
    display_name: str = Field(min_length=1, max_length=256)


class NetworkMappingCreate(SQLModel):
    project_id: uuid.UUID
    display_name: str = Field(min_length=1, max_length=256)
    node_table_id: uuid.UUID
    edge_table_id: Optional[uuid.UUID] = None
    node_id_col: str = Field(min_length=1, max_length=128)
    node_label_col: Optional[str] = Field(default=None, max_length=128)
    edge_source_col: str = Field(min_length=1, max_length=128)
    edge_target_col: str = Field(min_length=1, max_length=128)
    edge_weight_col: Optional[str] = Field(default=None, max_length=128)
    color_by_col: Optional[str] = Field(default=None, max_length=128)
    size_by_col: Optional[str] = Field(default=None, max_length=128)
    shape_by_col: Optional[str] = Field(default=None, max_length=128)
    filters: list[NetworkFilterSpec] = Field(default_factory=list)

    @field_validator("display_name")
    @classmethod
    def name_not_blank(cls, value: str) -> str:
        return _trim_required(value, "display_name")


class NetworkMappingUpdate(SQLModel):
    display_name: Optional[str] = Field(default=None, min_length=1, max_length=256)
    node_table_id: Optional[uuid.UUID] = None
    edge_table_id: Optional[uuid.UUID] = None
    node_id_col: Optional[str] = Field(default=None, min_length=1, max_length=128)
    node_label_col: Optional[str] = Field(default=None, max_length=128)
    edge_source_col: Optional[str] = Field(default=None, min_length=1, max_length=128)
    edge_target_col: Optional[str] = Field(default=None, min_length=1, max_length=128)
    edge_weight_col: Optional[str] = Field(default=None, max_length=128)
    color_by_col: Optional[str] = Field(default=None, max_length=128)
    size_by_col: Optional[str] = Field(default=None, max_length=128)
    shape_by_col: Optional[str] = Field(default=None, max_length=128)
    filters: Optional[list[NetworkFilterSpec]] = None

    @field_validator("display_name")
    @classmethod
    def normalize_name(cls, value: Optional[str]) -> Optional[str]:
        if value is None:
            return None
        return _trim_required(value, "display_name")

    @field_validator(
        "node_label_col",
        "edge_weight_col",
        "color_by_col",
        "size_by_col",
        "shape_by_col",
    )
    @classmethod
    def normalize_optional_col(cls, value: Optional[str]) -> Optional[str]:
        return _trim_or_none(value)


class NetworkMappingRead(SQLModel):
    id: uuid.UUID
    project_id: uuid.UUID
    project_branch_id: Optional[uuid.UUID] = None
    source_transform_id: Optional[uuid.UUID]
    display_name: str
    node_table_id: uuid.UUID
    edge_table_id: Optional[uuid.UUID]
    node_id_col: str
    node_label_col: Optional[str]
    edge_source_col: str
    edge_target_col: str
    edge_weight_col: Optional[str]
    color_by_col: Optional[str]
    size_by_col: Optional[str]
    shape_by_col: Optional[str]
    filters: list[dict]
    created_at: datetime
    updated_at: datetime
