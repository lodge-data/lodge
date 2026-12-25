"""Audited reuse of unchanged timeline values after a definition transition."""

from __future__ import annotations

import uuid
from datetime import datetime

from sqlalchemy import Column, DateTime, ForeignKey
from sqlmodel import Field, SQLModel


class EntityTimeSeriesCacheReuse(SQLModel, table=True):
    """One verified source revision, never a materialization completion marker.

    A certificate accepts older packed values only for the exact reference,
    input transaction, and definition transition the worker verified. A later
    reference edit or cache replacement must establish its own freshness.
    """

    __tablename__ = "entity_timeseries_cache_reuse"

    source_ref_id: uuid.UUID = Field(
        sa_column=Column(
            ForeignKey("entity_timeseries_source_refs.id", ondelete="CASCADE"),
            primary_key=True,
        )
    )
    cache_fingerprint: str = Field(primary_key=True, max_length=64)
    cache_updated_at: datetime = Field(
        sa_column=Column(DateTime(), primary_key=True, nullable=False)
    )
    definition_fingerprint: str = Field(max_length=64)
    source_transaction_id: uuid.UUID
    source_updated_at: datetime = Field(sa_column=Column(DateTime(timezone=True), nullable=False))
    identity_filter_key: str = Field(max_length=512)
    verified_at: datetime = Field(sa_column=Column(DateTime(timezone=True), nullable=False))
    materialization_run_id: uuid.UUID = Field(
        sa_column=Column(
            ForeignKey("tabular_ontology_materialization_runs.id", ondelete="CASCADE"),
            nullable=False,
            index=True,
        )
    )
