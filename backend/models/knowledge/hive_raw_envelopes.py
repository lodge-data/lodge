"""Immutable manifests for authenticated Hive sensor envelopes."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Optional

from sqlalchemy import (
    CheckConstraint,
    Column,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    event,
)
from sqlmodel import Field, SQLModel

from backend.models.base import TenantMixin, UUIDMixin, utcnow


class HiveRawEnvelope(UUIDMixin, TenantMixin, SQLModel, table=True):
    """Exact signed source bytes retained before ontology normalization."""

    __tablename__ = "hive_raw_envelopes"
    __table_args__ = (
        Index(
            "uq_hive_raw_envelope_message",
            "project_id",
            "observer",
            "message_id",
            unique=True,
        ),
        Index(
            "ix_hive_raw_envelope_project_capture",
            "tenant_id",
            "project_id",
            "captured_at",
        ),
        CheckConstraint("modality IN ('camera','ble')", name="ck_hive_raw_envelope_modality"),
        CheckConstraint(
            "initial_disposition IN ('accepted','rejected')",
            name="ck_hive_raw_envelope_disposition",
        ),
        CheckConstraint(
            "(initial_disposition = 'accepted' AND rejection_code IS NULL) OR "
            "(initial_disposition = 'rejected' AND rejection_code IS NOT NULL)",
            name="ck_hive_raw_envelope_rejection",
        ),
        CheckConstraint("size_bytes > 0", name="ck_hive_raw_envelope_size"),
        CheckConstraint(
            "content_hash ~ '^[0-9a-f]{64}$'",
            name="ck_hive_raw_envelope_content_hash",
        ),
        CheckConstraint(
            "signing_key_fingerprint ~ '^[0-9a-f]{64}$'",
            name="ck_hive_raw_envelope_signing_key_fingerprint",
        ),
    )

    project_id: uuid.UUID = Field(
        sa_column=Column(ForeignKey("projects.id", ondelete="CASCADE"), nullable=False)
    )
    observer: str = Field(sa_column=Column(String(64), nullable=False))
    message_id: uuid.UUID = Field(nullable=False)
    modality: str = Field(sa_column=Column(String(16), nullable=False))
    topic: str = Field(sa_column=Column(String(256), nullable=False))
    captured_at: datetime = Field(sa_column=Column(DateTime(timezone=True), nullable=False))
    received_at: datetime = Field(
        default_factory=utcnow,
        sa_column=Column(DateTime(timezone=True), nullable=False),
    )
    content_hash: str = Field(sa_column=Column(String(64), nullable=False))
    signing_key_fingerprint: str = Field(sa_column=Column(String(64), nullable=False))
    size_bytes: int = Field(sa_column=Column(Integer, nullable=False))
    blob_key: str = Field(sa_column=Column(Text, nullable=False))
    initial_disposition: str = Field(sa_column=Column(String(16), nullable=False))
    rejection_code: Optional[str] = Field(default=None, sa_column=Column(String(64)))


class HiveRawEnvelopeMutationError(RuntimeError):
    """An application path attempted to rewrite retained source evidence."""


@event.listens_for(HiveRawEnvelope, "before_update")
def _reject_raw_envelope_update(_mapper, _connection, _target) -> None:
    raise HiveRawEnvelopeMutationError("hive_raw_envelopes are immutable")


__all__ = ["HiveRawEnvelope", "HiveRawEnvelopeMutationError"]
