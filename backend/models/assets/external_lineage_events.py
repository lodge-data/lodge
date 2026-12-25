"""Inbound OpenLineage event landing table.

Append-only audit row for every OpenLineage RunEvent received
at the ingest endpoint. Operators inspect the admin viewer to
see what's flowing in from external producers (Spark, dbt,
Airflow, Databricks). The cross-system asset-id mapping that
would integrate these into Lodge's internal lineage graph
is plan-deferred — too many tenant-specific mapping decisions
to ship without first observing real-world payloads.

Idempotency: unique on ``(tenant_id, run_id, event_type)``.
A producer retrying delivery (the default behavior in Airflow's
OpenLineage emitter on transient failure) lands as the same
row, not a duplicate. ``event_time`` is intentionally NOT in
the unique key — some producers re-stamp on retry.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any

from sqlalchemy import Column, DateTime, Index
from sqlalchemy.dialects.postgresql import JSONB
from sqlmodel import Field, SQLModel

from backend.models.base import TenantMixin, UUIDMixin


class ExternalLineageEvent(UUIDMixin, TenantMixin, SQLModel, table=True):
    """One received OpenLineage RunEvent."""

    __tablename__ = "external_lineage_events"
    __table_args__ = (
        Index(
            "ix_external_lineage_run_id",
            "run_id",
        ),
        Index(
            "ix_external_lineage_tenant_created",
            "tenant_id",
            "created_at",
        ),
        Index(
            "uq_external_lineage_run_event",
            "tenant_id",
            "run_id",
            "event_type",
            unique=True,
            postgresql_nulls_not_distinct=True,
        ),
    )

    # Run identifier from the OpenLineage event. Spec says UUID
    # but we accept any non-empty string ≤ 64 chars at the
    # service layer — some lightweight producers emit
    # non-canonical IDs.
    run_id: str = Field(max_length=64)
    # START / COMPLETE / ABORT / FAIL — closed set validated
    # at the service layer.
    event_type: str = Field(max_length=16)
    event_time: datetime = Field(
        sa_column=Column(DateTime(timezone=True), nullable=False),
    )
    job_namespace: str = Field(max_length=512)
    job_name: str = Field(max_length=512)
    producer: str = Field(max_length=512)
    raw_event: dict[str, Any] = Field(
        default_factory=dict,
        sa_column=Column(JSONB, nullable=False),
    )
    created_at: datetime = Field(
        sa_column=Column(DateTime(timezone=True), nullable=False),
    )

    # Don't carry updated_at — append-only.


__all__ = ["ExternalLineageEvent"]
