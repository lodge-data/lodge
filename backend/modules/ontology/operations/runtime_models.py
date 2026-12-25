"""Response models for server-projected operational ontology reads."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any, Literal, Optional

from pydantic import BaseModel, Field


class RuntimeStatePill(BaseModel):
    name: str
    display_name: str
    color: Optional[str] = None
    terminal: bool = False


class RuntimeObjectTypeRead(BaseModel):
    name: str
    display_name: str
    icon: Optional[str] = None
    states: list[RuntimeStatePill]
    loaded_count: int = 0
    open_operation_count: int = 0
    pending_approval_count: int = 0


class RuntimeOperationRunRead(BaseModel):
    id: uuid.UUID
    operation_type_id: uuid.UUID
    operation_name: Optional[str] = None
    operation_display_name: Optional[str] = None
    status: str
    error: Optional[str] = None
    created_at: datetime
    updated_at: datetime
    approved_at: Optional[datetime] = None
    executed_at: Optional[datetime] = None


class RuntimeRelatedEntityRead(BaseModel):
    relationship_id: uuid.UUID
    relationship_type: str
    direction: str
    entity_id: uuid.UUID
    entity_type: str
    entity_type_display_name: str
    entity_type_icon: Optional[str] = None
    entity_stratum: str
    canonical_name: Optional[str]
    avatar_url: Optional[str] = None
    relationship_properties: dict[str, Any] = Field(default_factory=dict)


class RuntimeObjectRead(BaseModel):
    id: uuid.UUID
    entity_type: str
    entity_type_display_name: str
    canonical_name: Optional[str]
    state: str | None
    state_display_name: str
    state_visibility: Literal["accessible", "withheld"] = "accessible"
    state_context: dict[str, Any] = Field(default_factory=dict)
    properties: dict[str, Any] = Field(default_factory=dict)
    created_at: datetime
    updated_at: datetime
    open_operation_count: int = 0
    pending_approval_count: int = 0
    latest_operation: Optional[RuntimeOperationRunRead] = None
    related_entities: list[RuntimeRelatedEntityRead] = Field(default_factory=list)
    related_entity_count: int = 0
    related_entities_truncated: bool = False


class OperationsRuntimeRead(BaseModel):
    object_types: list[RuntimeObjectTypeRead]
    objects: list[RuntimeObjectRead]
    limit: int = 200
    offset: int = 0
    has_more: bool = False
    next_offset: Optional[int] = None
    total: Optional[int] = None
    truncated: bool = False


__all__ = [
    "OperationsRuntimeRead",
    "RuntimeObjectRead",
    "RuntimeObjectTypeRead",
    "RuntimeOperationRunRead",
    "RuntimeRelatedEntityRead",
    "RuntimeStatePill",
]
