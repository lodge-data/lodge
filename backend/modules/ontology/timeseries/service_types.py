"""Public result of a single time-series read."""

import uuid
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Literal


@dataclass(frozen=True)
class TimeSeriesRead:
    entity_id: uuid.UUID
    property_name: str
    datatable_id: uuid.UUID | None
    timestamp_column: str | None
    value_column: str | None
    source_kind: Literal["datatable", "direct", "mixed"]
    value_type: str
    granularity: str
    start: datetime
    end: datetime
    point_count: int
    truncated: bool
    points: list[dict[str, Any]]  # timestamp/value plus optional source_ref_id
