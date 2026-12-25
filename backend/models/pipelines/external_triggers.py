"""Inbound external-event trigger credentials and delivery audit rows."""

from __future__ import annotations

import uuid
from typing import Any, Optional

from sqlalchemy import CheckConstraint, Column, ForeignKey, Index, Text
from sqlalchemy.dialects.postgresql import JSONB
from sqlmodel import Field, SQLModel, UniqueConstraint

from backend.models.base import TenantMixin, TimestampMixin, UUIDMixin


class ManagedPipelineExternalTriggerCredential(
    UUIDMixin, TimestampMixin, TenantMixin, SQLModel, table=True
):
    """Encrypted HMAC secret for one inbound pipeline trigger."""

    __tablename__ = "managed_pipeline_external_trigger_credentials"
    __table_args__ = (
        UniqueConstraint("trigger_id", name="uq_pipeline_external_trigger_credential"),
        Index("ix_pipeline_external_trigger_credentials_project", "tenant_id", "project_id"),
    )

    trigger_id: uuid.UUID = Field(
        sa_column=Column(
            ForeignKey("managed_pipeline_triggers.id", ondelete="CASCADE"),
            nullable=False,
            index=True,
        )
    )
    project_id: uuid.UUID = Field(
        sa_column=Column(ForeignKey("projects.id", ondelete="CASCADE"), nullable=False)
    )
    secret_encrypted: str = Field(sa_column=Column(Text, nullable=False))
    secret_hint: str = Field(max_length=16)


class ManagedPipelineExternalTriggerDelivery(
    UUIDMixin, TimestampMixin, TenantMixin, SQLModel, table=True
):
    """Immutable accepted external event and its idempotent run linkage."""

    __tablename__ = "managed_pipeline_external_trigger_deliveries"
    __table_args__ = (
        UniqueConstraint("trigger_id", "event_id", name="uq_pipeline_external_trigger_event"),
        CheckConstraint(
            "status IN ('accepted','enqueued','failed')",
            name="ck_pipeline_external_trigger_delivery_status",
        ),
        Index(
            "ix_pipeline_external_trigger_deliveries_trigger",
            "trigger_id",
            "created_at",
        ),
        Index(
            "ix_pipeline_external_trigger_deliveries_project",
            "tenant_id",
            "project_id",
            "created_at",
        ),
    )

    trigger_id: uuid.UUID = Field(
        sa_column=Column(
            ForeignKey("managed_pipeline_triggers.id", ondelete="RESTRICT"),
            nullable=False,
            index=True,
        )
    )
    definition_id: uuid.UUID = Field(
        sa_column=Column(
            ForeignKey("managed_pipeline_definitions.id", ondelete="RESTRICT"),
            nullable=False,
            index=True,
        )
    )
    project_id: uuid.UUID = Field(
        sa_column=Column(ForeignKey("projects.id", ondelete="CASCADE"), nullable=False)
    )
    run_id: Optional[uuid.UUID] = Field(
        default=None,
        sa_column=Column(
            ForeignKey("managed_pipeline_runs.id", ondelete="SET NULL"),
            nullable=True,
            index=True,
        ),
    )
    event_id: str = Field(max_length=180)
    payload: dict[str, Any] = Field(sa_column=Column(JSONB, nullable=False))
    payload_sha256: str = Field(max_length=64)
    status: str = Field(default="accepted", max_length=32)
    error: Optional[str] = Field(default=None, sa_column=Column(Text, nullable=True))
