"""Audit-chain verification run history model (M03)."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Optional

from sqlmodel import Field, SQLModel

from backend.models.base import UUIDMixin

STATUS_VERIFIED = "verified"
STATUS_TAMPERED = "tampered"
STATUS_TRUNCATED = "truncated"

SOURCE_MANUAL = "manual"
SOURCE_SCHEDULED = "scheduled"


class AuditChainVerification(UUIDMixin, SQLModel, table=True):
    __tablename__ = "audit_chain_verifications"

    started_at: datetime = Field(sa_column_kwargs={"nullable": False})
    finished_at: datetime = Field(sa_column_kwargs={"nullable": False})
    status: str = Field(max_length=16, sa_column_kwargs={"nullable": False})
    total_rows: int = Field(sa_column_kwargs={"nullable": False})
    verified_rows: int = Field(sa_column_kwargs={"nullable": False})
    first_tamper_id: Optional[uuid.UUID] = Field(default=None)
    first_tamper_reason: Optional[str] = Field(default=None)
    duration_ms: int = Field(sa_column_kwargs={"nullable": False})
    actor_user_id: Optional[uuid.UUID] = Field(
        default=None,
        foreign_key="users.id",
    )
    source: str = Field(
        default=SOURCE_MANUAL,
        max_length=16,
        sa_column_kwargs={"nullable": False},
    )


class AuditChainVerificationRead(SQLModel):
    model_config = {"from_attributes": True}

    id: uuid.UUID
    started_at: datetime
    finished_at: datetime
    status: str
    total_rows: int
    verified_rows: int
    first_tamper_id: Optional[uuid.UUID]
    first_tamper_reason: Optional[str]
    duration_ms: int
    source: str


__all__ = [
    "SOURCE_MANUAL",
    "SOURCE_SCHEDULED",
    "STATUS_TAMPERED",
    "STATUS_TRUNCATED",
    "STATUS_VERIFIED",
    "AuditChainVerification",
    "AuditChainVerificationRead",
]
