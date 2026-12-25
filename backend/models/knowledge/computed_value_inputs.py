"""What a computed property value was derived from.

A governed operation run or a pipeline ``property_writeback`` step writes a
value onto an entity; ``ontology_property_provenance`` records which run wrote
it. This table records what that run read: one row per input entity, with a
fingerprint of each input property's value and the entity's valid-time window
as they stood when the run read them. A computed value is stale when any of
those inputs no longer matches the graph.

Rows are facts about their run. They carry no branch label of their own and
inherit the run's scope: they are written in the run's transaction, cascade
with it, and are only reached through a provenance row that names the run.
``entity_id`` is the input's logical (Main) identity, so the comparison
resolves to whatever version of that entity the reader's checkout sees.
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Optional

from sqlalchemy import CheckConstraint, Column, DateTime, ForeignKey, Index, String, text
from sqlalchemy.dialects.postgresql import JSONB
from sqlmodel import Field, SQLModel

from backend.models.base import TenantMixin, UUIDMixin, utcnow

COMPUTED_VALUE_INPUTS_TABLE = "computed_value_inputs"


class ComputedValueInput(UUIDMixin, TenantMixin, SQLModel, table=True):
    """One entity a producing run read, and the fingerprint of what it read."""

    __tablename__ = COMPUTED_VALUE_INPUTS_TABLE
    __table_args__ = (
        CheckConstraint(
            "(operation_run_id IS NOT NULL AND pipeline_run_id IS NULL AND node_key IS NULL)"
            " OR (operation_run_id IS NULL AND pipeline_run_id IS NOT NULL"
            " AND node_key IS NOT NULL)",
            name="ck_computed_value_inputs_one_producer",
        ),
        Index(
            "uq_computed_value_inputs_operation_entity",
            "operation_run_id",
            "entity_id",
            unique=True,
            postgresql_where=text("operation_run_id IS NOT NULL"),
        ),
        Index(
            "uq_computed_value_inputs_pipeline_entity",
            "pipeline_run_id",
            "node_key",
            "entity_id",
            unique=True,
            postgresql_where=text("pipeline_run_id IS NOT NULL"),
        ),
        Index("ix_computed_value_inputs_tenant_id", "tenant_id"),
    )

    # Redeclared without the mixin's single-column index; the tenant index is
    # declared above under its migrated name.
    tenant_id: Optional[uuid.UUID] = Field(default=None)
    operation_run_id: Optional[uuid.UUID] = Field(
        default=None,
        sa_column=Column(
            ForeignKey("ontology_operation_runs.id", ondelete="CASCADE"), nullable=True
        ),
    )
    pipeline_run_id: Optional[uuid.UUID] = Field(
        default=None,
        sa_column=Column(ForeignKey("managed_pipeline_runs.id", ondelete="CASCADE"), nullable=True),
    )
    node_key: Optional[str] = Field(default=None, sa_column=Column(String(256), nullable=True))
    # Soft reference: an input entity that is later deleted must still be
    # reported as a changed input, not silently drop out of the record.
    entity_id: uuid.UUID
    #: property name -> value fingerprint at read time (null: the property was absent).
    property_fingerprints: dict = Field(
        default_factory=dict, sa_column=Column(JSONB, nullable=False)
    )
    valid_from: Optional[datetime] = Field(
        default=None, sa_column=Column(DateTime(timezone=True), nullable=True)
    )
    valid_to: Optional[datetime] = Field(
        default=None, sa_column=Column(DateTime(timezone=True), nullable=True)
    )
    created_at: datetime = Field(
        default_factory=utcnow,
        sa_column=Column(DateTime(timezone=True), nullable=False),
    )


__all__ = ["COMPUTED_VALUE_INPUTS_TABLE", "ComputedValueInput"]
