"""Durable authenticated webhook deliveries, retained as ingestion evidence."""

import uuid
from datetime import datetime

from sqlalchemy import Column, DateTime, ForeignKey, Index, Text, text
from sqlmodel import Field, SQLModel

from backend.models.base import TenantMixin, utcnow


class ConnectorWebhookEvent(TenantMixin, SQLModel, table=True):
    __tablename__ = "connector_webhook_events"
    __table_args__ = (
        Index("ix_connector_webhook_events_pending", "job_id", "received_at"),
        Index(
            "ix_connector_webhook_events_unclaimed",
            "connector_id",
            "received_at",
            postgresql_where=text(
                "job_id IS NULL AND pipeline_run_id IS NULL AND processed_at IS NULL"
            ),
        ),
        Index(
            "ix_connector_webhook_events_pipeline_run",
            "pipeline_run_id",
            postgresql_where=text("pipeline_run_id IS NOT NULL"),
        ),
    )

    connector_id: uuid.UUID = Field(
        foreign_key="connector_configs.id", primary_key=True, ondelete="CASCADE"
    )
    event_id: str = Field(primary_key=True, max_length=64)
    project_id: uuid.UUID = Field(foreign_key="projects.id", ondelete="CASCADE", index=True)
    raw_body: str = Field(sa_column=Column(Text, nullable=False))
    received_at: datetime = Field(
        default_factory=utcnow, sa_column=Column(DateTime(timezone=True), nullable=False)
    )
    processed_at: datetime | None = Field(default=None, sa_column=Column(DateTime(timezone=True)))
    # The pipeline run that claimed this event when the run was created. The
    # run's sync step reads exactly the events it claimed.
    pipeline_run_id: uuid.UUID | None = Field(default=None)
    job_id: uuid.UUID | None = Field(
        default=None,
        sa_column=Column(
            ForeignKey(
                "ingestion_jobs.id", ondelete="SET NULL", deferrable=True, initially="DEFERRED"
            ),
            nullable=True,
        ),
    )
