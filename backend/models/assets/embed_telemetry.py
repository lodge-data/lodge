"""Privacy-bounded interaction telemetry for public embeds."""

from __future__ import annotations

import uuid
from typing import Any

from sqlalchemy import Column, ForeignKey, Index, String
from sqlalchemy.dialects.postgresql import JSONB
from sqlmodel import Field, SQLModel

from backend.models.base import TenantMixin, TimestampMixin, UUIDMixin


class PublicEmbedTelemetry(
    UUIDMixin,
    TimestampMixin,
    TenantMixin,
    SQLModel,
    table=True,
):
    """One allowlisted browser event from a public embed session."""

    __tablename__ = "public_embed_telemetry"
    __table_args__ = (
        Index(
            "ix_public_embed_telemetry_token_created",
            "embed_token_id",
            "created_at",
        ),
        Index(
            "ix_public_embed_telemetry_tenant_event_created",
            "tenant_id",
            "event_type",
            "created_at",
        ),
    )

    embed_token_id: uuid.UUID = Field(
        sa_column=Column(
            ForeignKey("asset_embed_tokens.id", ondelete="CASCADE"),
            nullable=False,
        ),
    )
    session_id: uuid.UUID = Field(nullable=False)
    event_type: str = Field(
        max_length=48,
        sa_column=Column(String(length=48), nullable=False),
    )
    properties: dict[str, Any] = Field(
        default_factory=dict,
        sa_column=Column(JSONB, nullable=False, server_default="{}"),
    )


__all__ = ["PublicEmbedTelemetry"]
