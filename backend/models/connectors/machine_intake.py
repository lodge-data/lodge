"""Machine telemetry receive endpoints and their immutable raw message ledger."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Optional

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    Column,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    LargeBinary,
    String,
    Text,
    event,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlmodel import Field, SQLModel

from backend.models.base import TenantMixin, TimestampMixin, UUIDMixin, utcnow

CONNECTION_STATES = ("not_configured", "disconnected", "connecting", "connected", "error")
TRANSPORTS = ("mqtt", "http")
DISPOSITIONS = ("accepted", "ignored", "rejected")


class MachineIntakeSource(UUIDMixin, TimestampMixin, TenantMixin, SQLModel, table=True):
    """The receive endpoint of one Machine telemetry connector.

    The connector owns everything an operator configures: name, transport,
    broker settings and password, and the stream mapping. This row holds only
    what receiving needs at message rate: the gateway token hash, the broker
    connection state the intake worker reports, and the message counters.
    """

    __tablename__ = "machine_intake_sources"
    __table_args__ = (
        Index("uq_machine_intake_source_token", "token_hash", unique=True),
        Index("uq_machine_intake_source_connector", "connector_config_id", unique=True),
        CheckConstraint(
            "connection_state IN "
            "('not_configured','disconnected','connecting','connected','error')",
            name="ck_machine_intake_source_connection",
        ),
    )

    project_id: uuid.UUID = Field(
        sa_column=Column(ForeignKey("projects.id", ondelete="CASCADE"), nullable=False, index=True)
    )
    connector_config_id: uuid.UUID = Field(
        sa_column=Column(
            ForeignKey("connector_configs.id", ondelete="CASCADE"), nullable=False
        )
    )
    token_hash: str = Field(sa_column=Column(String(64), nullable=False))
    token_prefix: str = Field(sa_column=Column(String(16), nullable=False))

    connection_state: str = Field(
        default="not_configured",
        sa_column=Column(String(16), nullable=False, server_default=text("'not_configured'")),
    )
    worker_heartbeat_at: Optional[datetime] = Field(
        default=None, sa_column=Column(DateTime(timezone=True))
    )
    last_connected_at: Optional[datetime] = Field(
        default=None, sa_column=Column(DateTime(timezone=True))
    )
    last_message_at: Optional[datetime] = Field(
        default=None, sa_column=Column(DateTime(timezone=True))
    )
    last_flush_at: Optional[datetime] = Field(
        default=None, sa_column=Column(DateTime(timezone=True))
    )
    last_error_at: Optional[datetime] = Field(
        default=None, sa_column=Column(DateTime(timezone=True))
    )
    last_error: Optional[str] = Field(default=None, sa_column=Column(Text))
    messages_received: int = Field(
        default=0, sa_column=Column(BigInteger, nullable=False, server_default=text("0"))
    )
    messages_accepted: int = Field(
        default=0, sa_column=Column(BigInteger, nullable=False, server_default=text("0"))
    )
    messages_duplicate: int = Field(
        default=0, sa_column=Column(BigInteger, nullable=False, server_default=text("0"))
    )
    messages_ignored: int = Field(
        default=0, sa_column=Column(BigInteger, nullable=False, server_default=text("0"))
    )
    messages_rejected: int = Field(
        default=0, sa_column=Column(BigInteger, nullable=False, server_default=text("0"))
    )
    rejection_counts: dict[str, int] = Field(
        default_factory=dict,
        sa_column=Column(JSONB, nullable=False, server_default=text("'{}'::jsonb")),
    )


class MachineRawEnvelope(UUIDMixin, TenantMixin, SQLModel, table=True):
    """The exact bytes of one received message, kept before interpretation."""

    __tablename__ = "machine_raw_envelopes"
    __table_args__ = (
        Index("uq_machine_raw_envelope_message", "source_id", "message_key", unique=True),
        Index("ix_machine_raw_envelope_source_received", "source_id", "received_at"),
        Index("ix_machine_raw_envelope_project_received", "project_id", "received_at"),
        CheckConstraint("transport IN ('mqtt','http')", name="ck_machine_raw_envelope_transport"),
        CheckConstraint(
            "disposition IN ('accepted','ignored','rejected')",
            name="ck_machine_raw_envelope_disposition",
        ),
        CheckConstraint(
            "(disposition = 'accepted' AND rejection_code IS NULL) OR "
            "(disposition IN ('ignored','rejected') AND rejection_code IS NOT NULL)",
            name="ck_machine_raw_envelope_rejection",
        ),
        CheckConstraint("size_bytes > 0", name="ck_machine_raw_envelope_size"),
        CheckConstraint(
            "content_hash ~ '^[0-9a-f]{64}$'", name="ck_machine_raw_envelope_content_hash"
        ),
    )

    project_id: uuid.UUID = Field(
        sa_column=Column(ForeignKey("projects.id", ondelete="CASCADE"), nullable=False)
    )
    source_id: uuid.UUID = Field(
        sa_column=Column(
            ForeignKey("machine_intake_sources.id", ondelete="CASCADE"), nullable=False
        )
    )
    message_key: str = Field(sa_column=Column(String(512), nullable=False))
    transport: str = Field(sa_column=Column(String(8), nullable=False))
    topic: str = Field(sa_column=Column(Text, nullable=False))
    captured_at: Optional[datetime] = Field(default=None, sa_column=Column(DateTime(timezone=True)))
    received_at: datetime = Field(
        default_factory=utcnow, sa_column=Column(DateTime(timezone=True), nullable=False)
    )
    content_hash: str = Field(sa_column=Column(String(64), nullable=False))
    size_bytes: int = Field(sa_column=Column(Integer, nullable=False))
    # The exact received bytes, compressed per ``payload_encoding``. ``content_hash`` and
    # ``size_bytes`` describe the original bytes, so integrity is checked after decoding.
    payload: bytes = Field(sa_column=Column(LargeBinary, nullable=False))
    payload_encoding: str = Field(
        default="zlib",
        sa_column=Column(String(8), nullable=False, server_default=text("'zlib'")),
    )
    disposition: str = Field(sa_column=Column(String(16), nullable=False))
    rejection_code: Optional[str] = Field(default=None, sa_column=Column(String(64)))


class MachineRawEnvelopeMutationError(RuntimeError):
    """An application path attempted to rewrite retained source evidence."""


@event.listens_for(MachineRawEnvelope, "before_update")
def _reject_raw_envelope_update(_mapper, _connection, _target) -> None:
    raise MachineRawEnvelopeMutationError("machine_raw_envelopes are immutable")


__all__ = [
    "CONNECTION_STATES",
    "DISPOSITIONS",
    "TRANSPORTS",
    "MachineIntakeSource",
    "MachineRawEnvelope",
    "MachineRawEnvelopeMutationError",
]
