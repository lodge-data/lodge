"""Bounded request contracts for ontology batch reads."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Literal, Optional

from pydantic import BaseModel, Field, model_validator

from backend.api.ontology.entity_hydration import MAX_FIELDS, EntityView
from backend.modules.ontology.timeseries.summary import HistorySummaryRequest

MAX_RELATIONSHIP_BATCH = 200
MAX_SNAPSHOT_BATCH = 500
MAX_SUMMARY_BATCH = 500
MAX_SUMMARY_COHORT = 10_000
MAX_SUMMARY_CELLS = 250_000
# A columnar cell is a few bytes (bare number) instead of an array of stats, so
# a cohort page can carry four times the cells for a smaller response.
MAX_COLUMNAR_SUMMARY_CELLS = 1_000_000


class RelationshipBatchRequest(BaseModel):
    entity_ids: list[uuid.UUID] = Field(min_length=1, max_length=MAX_RELATIONSHIP_BATCH)
    relationship_type: Optional[str] = Field(default=None, max_length=200)
    valid_at: Optional[datetime] = None
    valid_from: Optional[datetime] = None
    valid_to: Optional[datetime] = None
    limit_per_entity: int = Field(default=50, ge=1, le=100)
    view: Literal["full", "summary"] = "full"


class TimeSeriesCohortRequest(BaseModel):
    entity_type: str = Field(min_length=1, max_length=200)
    prop: list[str] = Field(default_factory=list, max_length=16)
    group_filters: dict[str, list[str]] = Field(default_factory=dict)
    fields: list[str] = Field(default_factory=list, max_length=MAX_FIELDS)
    view: EntityView = "full"
    limit: int = Field(default=1_000, ge=1, le=MAX_SUMMARY_COHORT)
    cursor: uuid.UUID | None = None


class SnapshotBatchRequest(BaseModel):
    entity_ids: list[uuid.UUID] = Field(default_factory=list, max_length=MAX_SNAPSHOT_BATCH)
    cohort: TimeSeriesCohortRequest | None = None
    as_of: datetime
    include_history: bool = False
    history_summary: HistorySummaryRequest | None = None
    include_snapshot: bool = True
    property_names: Optional[list[str]] = Field(default=None, max_length=MAX_FIELDS)

    @model_validator(mode="after")
    def select_entities_or_cohort(self) -> "SnapshotBatchRequest":
        if bool(self.entity_ids) == bool(self.cohort):
            raise ValueError("Provide either entity_ids or cohort, but not both.")
        if self.cohort is not None and (self.history_summary is None or self.include_snapshot):
            raise ValueError("A cohort requires history_summary and include_snapshot=false.")
        return self


__all__ = [
    "MAX_COLUMNAR_SUMMARY_CELLS",
    "MAX_SUMMARY_BATCH",
    "MAX_SUMMARY_CELLS",
    "RelationshipBatchRequest",
    "SnapshotBatchRequest",
    "TimeSeriesCohortRequest",
]
