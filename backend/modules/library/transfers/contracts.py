"""Public transfer state; credentials and captured evidence never leave the ledger."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field

from backend.modules.library.schemas import ItemRefIn


class TransferRequest(BaseModel):
    operation: Literal["copy", "download"]
    items: list[ItemRefIn] = Field(min_length=1, max_length=5000)
    destination_id: uuid.UUID | None = None


class TransferStatus(BaseModel):
    id: uuid.UUID
    operation: Literal["copy", "download"]
    state: Literal["queued", "running", "succeeded", "failed", "cancelled"]
    completed: int
    total: int
    current_label: str | None
    message: str | None
    error: str | None
    cancel_requested: bool
    results_count: int
    downloadable: bool
    created_at: datetime


class TransferResults(BaseModel):
    items: list[ItemRefIn]
    has_more: bool
