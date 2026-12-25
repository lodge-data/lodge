"""Admin quality rule API schemas."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any, Optional

from pydantic import BaseModel

from backend.modules.assets import AssetKind


class QualityRuleCreate(BaseModel):
    asset_kind: AssetKind
    asset_id: uuid.UUID
    name: str
    rule_type: str
    config: Optional[dict[str, Any]] = None
    description: Optional[str] = None
    enabled: bool = True
    required: bool = False
    schedule_cron: Optional[str] = None


class QualityRuleUpdate(BaseModel):
    name: Optional[str] = None
    config: Optional[dict[str, Any]] = None
    description: Optional[str] = None
    enabled: Optional[bool] = None
    required: Optional[bool] = None
    schedule_cron: Optional[str] = None


class QualityRuleOut(BaseModel):
    model_config = {"from_attributes": True}

    id: uuid.UUID
    asset_kind: str
    asset_id: uuid.UUID
    name: str
    rule_type: str
    config: Optional[dict[str, Any]]
    description: Optional[str]
    enabled: bool
    required: bool
    schedule_cron: Optional[str]
    last_scheduled_run_at: Optional[datetime]
    next_scheduled_run_at: Optional[datetime]
    next_retry_at: Optional[datetime]
    retry_count: int
    asset_name: Optional[str] = None
    latest_outcome: Optional[str] = None
    latest_message: Optional[str] = None
    latest_ran_at: Optional[datetime] = None
    created_at: datetime
    updated_at: datetime


class QualityRuleListResponse(BaseModel):
    rules: list[QualityRuleOut]
    rule_types: list[str]


class QualityRuleTypeDefinition(BaseModel):
    rule_type: str
    display_name: str
    description: str
    supported: bool
    config_schema: dict[str, Any]


class QualityRuleTypeDefinitionsResponse(BaseModel):
    rule_types: list[QualityRuleTypeDefinition]


class QualityRuleAssetOption(BaseModel):
    id: str
    kind: str
    name: str
    description: str = ""
    project_id: Optional[str] = None
    project_name: Optional[str] = None


class QualityRuleAssetOptionsResponse(BaseModel):
    total: int
    hits: list[QualityRuleAssetOption]
