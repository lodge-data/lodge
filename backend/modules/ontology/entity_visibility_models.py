"""Shared result types for governed entity visibility reads."""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import datetime
from typing import Any


@dataclass(frozen=True)
class EntityPageRow:
    entity_id: uuid.UUID
    sort_value: Any
    entity_type: str = ""
    canonical_name: str = ""
    mention_count: int = 0
    projected_properties: dict[str, Any] | None = None
    total_count: int | None = None
    created_at: datetime | None = None
    updated_at: datetime | None = None


__all__ = ["EntityPageRow"]
