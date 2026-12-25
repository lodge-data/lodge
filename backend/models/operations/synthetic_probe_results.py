"""Synthetic probe result model (M02)."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Optional

from sqlmodel import Field, SQLModel

from backend.models.base import UUIDMixin

STATUS_OK = "ok"
STATUS_FAILED = "failed"


class SyntheticProbeResult(UUIDMixin, SQLModel, table=True):
    __tablename__ = "synthetic_probe_results"

    probe_name: str = Field(max_length=64, sa_column_kwargs={"nullable": False})
    started_at: datetime = Field(sa_column_kwargs={"nullable": False})
    finished_at: datetime = Field(sa_column_kwargs={"nullable": False})
    status: str = Field(max_length=16, sa_column_kwargs={"nullable": False})
    duration_ms: int = Field(sa_column_kwargs={"nullable": False})
    error_text: Optional[str] = Field(default=None)


class SyntheticProbeResultRead(SQLModel):
    model_config = {"from_attributes": True}

    id: uuid.UUID
    probe_name: str
    started_at: datetime
    finished_at: datetime
    status: str
    duration_ms: int
    error_text: Optional[str]


__all__ = [
    "STATUS_FAILED",
    "STATUS_OK",
    "SyntheticProbeResult",
    "SyntheticProbeResultRead",
]
