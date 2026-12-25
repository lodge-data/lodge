"""Schemas for manual citation authoring routes."""

from __future__ import annotations

import uuid
from typing import Any, Optional

from pydantic import BaseModel, Field

from backend.modules.assets import AssetKind


class AssetRef(BaseModel):
    kind: AssetKind
    id: uuid.UUID


class CitationCreate(BaseModel):
    citing_asset: AssetRef
    cited_asset: AssetRef
    edge_type: str = Field(min_length=1, max_length=64)
    citing_locator: Optional[dict[str, Any]] = None
    cited_locator: Optional[dict[str, Any]] = None


class CitationUpdate(BaseModel):
    cited_asset: AssetRef | None = None
    edge_type: str | None = Field(default=None, min_length=1, max_length=64)
    citing_locator: Optional[dict[str, Any]] = None
    cited_locator: Optional[dict[str, Any]] = None


class CitationEdgeTypesOut(BaseModel):
    edge_types: list[str]


__all__ = [
    "AssetRef",
    "CitationCreate",
    "CitationEdgeTypesOut",
    "CitationUpdate",
]
