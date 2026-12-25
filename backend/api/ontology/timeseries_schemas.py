"""Response schemas for entity time-series reads and writes.

The snapshot batch has two request forms -- explicit ``entity_ids`` and a
``cohort`` -- that share this envelope with different optional keys, and
summaries come back as objects or, with ``wire_format="compact"`` or
``"columnar"``, as positional arrays described by ``summary_format``.
Documented, not enforced:
see ``backend/api/response_docs.py``.
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, Field

from backend.api.ontology.entity_schemas import (
    EntityBatchRef,
    EntityRow,
    TimeseriesSnapshotValue,
)
from backend.api.response_docs import OpenResponse


class TimeseriesSummaryStats(OpenResponse):
    """Aggregates for one property; value_fields narrows which keys appear."""

    count: int | None = None
    numeric_count: int | None = None
    sum: float | None = None
    mean: float | None = None
    min: Any = None
    max: Any = None
    first: Any = None
    last: Any = None
    source_ref_ids: list[str] | None = None


class TimeseriesSummary(OpenResponse):
    window: str | None = Field(default=None, description="Present for named windows only.")
    group: dict[str, Any]
    observation_count: int
    timestamps: list[str]
    values: dict[str, TimeseriesSummaryStats] | None = Field(
        default=None, description="Keyed by property name."
    )


class TimeseriesSummaryFormat(OpenResponse):
    """Decodes compact summaries: each summary is a positional array.

    Versions 1 and 2 (``compact``) give each summary a stats array per property.
    Version 3 (``columnar``) stores each summary as ``[window_index | null,
    group_index, observation_count, timestamp_indexes, cells]``: ``group_index``
    points into ``groups``, and a cell is ``null`` (absent), a bare number (one
    numeric observation: count and numeric_count are 1, source_ref_ids is empty,
    and every other requested field equals the number), a bare string or boolean
    (one non-numeric observation: count 1, numeric_count 0, sum/mean/min/max
    null, first and last the value, source_ref_ids empty), or the stats array.
    """

    version: int
    group_by: list[str]
    groups: list[list[Any]] | None = Field(
        default=None, description="Version 3: distinct group value lists, in group_by order."
    )
    property_names: list[str]
    value_fields: list[str]
    timestamps: list[str]
    windows: list[str] | None = None


class TimeseriesSummaryWindow(OpenResponse):
    start: datetime
    end: datetime


class TimeseriesSummaryProjection(OpenResponse):
    status: str = Field(description='"miss", "current", or "stale".')
    fresh: bool
    revision: str | None = None


class TimeseriesTransitionPair(OpenResponse):
    """Entity outcomes between two consecutive requested windows."""

    from_: str = Field(alias="from", description="Earlier window key.")
    to: str = Field(description="Later window key.")
    moved: int
    stayed: int
    unsequenced: int = Field(
        description="In both windows, but the bounds do not order the two memberships."
    )
    departed: int = Field(description="In the earlier window only.")
    arrived: int = Field(description="In the later window only.")


class TimeseriesTransitionWithin(OpenResponse):
    window: str
    moved: int = Field(description="Sequenced group changes inside this window.")


class TimeseriesSummaryTransitions(OpenResponse):
    """Transitions along one group-by dimension between consecutive requested windows.

    ``counts`` rows are ``[pair_index, keys, present, moved, stayed, departed,
    unsequenced]`` with ``keys`` aligned to ``count_by`` and evaluated on each
    entity's membership in the pair's earlier window. ``membership_counts`` rows
    are ``[window_index, keys, memberships, entities]`` over every membership in
    the window. ``rows`` follow ``row_columns``: window positions index
    ``windows``, value lists align with ``values``, and ``prior_values`` is the
    entity's last membership in the window before ``from_window`` (null when
    that window was not requested or held no membership).
    """

    dimension: str
    windows: list[str]
    values: list[str]
    pairs: list[TimeseriesTransitionPair]
    within: list[TimeseriesTransitionWithin]
    count_by: list[str]
    count_columns: list[str]
    counts: list[list[Any]]
    membership_counts: list[list[Any]]
    row_columns: list[str]
    rows: list[list[Any]]
    row_count: int = Field(description="Rows across every page of this read.")
    has_more: bool
    next_cursor: str | None = Field(
        default=None, description="Pass as projection.transitions.cursor for the next page."
    )


class TimeseriesSnapshotItem(OpenResponse):
    entity_id: uuid.UUID
    values: list[TimeseriesSnapshotValue] = Field(
        default_factory=list, description="Empty for unreadable entities or include_snapshot=false."
    )
    histories: dict[str, Any] | None = Field(
        default=None,
        description=(
            "With include_history: point lists keyed by property name; a withheld "
            "unreadable properties are absent."
        ),
    )
    summaries: list[TimeseriesSummary | list[Any]] | None = Field(
        default=None,
        description="With history_summary: objects, or positional arrays in compact format.",
    )
    entity: EntityRow | None = Field(default=None, description="Cohort requests: the entity row.")


class TimeseriesSnapshotBatch(OpenResponse):
    as_of: datetime | None = None
    items: list[TimeseriesSnapshotItem]
    refs: list[EntityBatchRef] | None = Field(
        default=None,
        title="EntityBatchRefs",
        description=(
            "One entry per requested id, in request order, when the request listed "
            "`entity_ids`: merged ids redirect to their survivor, deleted ids carry "
            "their tombstone and unreadable ids are `not_found`."
        ),
    )
    histories_complete: bool | None = None
    summaries_complete: bool | None = None
    summary_window: TimeseriesSummaryWindow | None = None
    summary_format: TimeseriesSummaryFormat | None = None
    summary_projection: TimeseriesSummaryProjection | None = Field(
        default=None, description="Cohort requests only."
    )
    summary_index: dict[str, Any] | None = Field(
        default=None, description="Cohort projection requests only."
    )
    summary_transitions: TimeseriesSummaryTransitions | None = Field(
        default=None, description="Cohort projection requests with transitions only."
    )
    requested_limit: int | None = None
    effective_limit: int | None = None
    has_more: bool | None = None
    next_cursor: str | None = None


class SummaryProjectionRetryDetail(BaseModel):
    code: Literal["summary_projection_warming", "summary_projection_unavailable"]
    message: str
    retry_after_seconds: int | None = Field(
        default=None,
        description="Seconds to wait before retrying; also sent as the Retry-After header.",
    )


class SummaryProjectionRetryResponse(BaseModel):
    """503 body of a cohort summary projection read that cannot be served yet."""

    detail: SummaryProjectionRetryDetail


SUMMARY_PROJECTION_RETRY_RESPONSE: dict[str, Any] = {
    "model": SummaryProjectionRetryResponse,
    "description": (
        "A summary projection's first build did not finish inside the request's "
        "wait budget. Retry after the Retry-After header; detail.code is "
        "summary_projection_warming. A shape that has ever been built is served "
        "from its last complete revision and never returns this response."
    ),
}


class TimeseriesObservationWrite(OpenResponse):
    observation_id: uuid.UUID
    observed_at: datetime
    valid_from: datetime | None
    valid_to: datetime | None
    created: bool = Field(
        description="false when an existing observation was replayed instead of written."
    )


class TimeseriesObservationsInserted(OpenResponse):
    entity_id: uuid.UUID = Field(
        description="On a checked-out branch this is the branch working copy's id."
    )
    property_name: str
    inserted: int
    replayed: int
    observations: list[TimeseriesObservationWrite]


__all__ = [
    "TimeseriesObservationWrite",
    "TimeseriesObservationsInserted",
    "TimeseriesSnapshotBatch",
    "TimeseriesSnapshotItem",
    "TimeseriesSummary",
    "TimeseriesSummaryFormat",
    "TimeseriesSummaryProjection",
    "TimeseriesSummaryStats",
    "TimeseriesSummaryWindow",
]
