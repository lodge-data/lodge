"""Shared scalar time-series read path.

DataTable refs and direct observations use one set of bounds, coercion, and
caps for the HTTP and agent surfaces. SQL identifier admission and identity
filter construction live in ``timeseries/sql`` and are shared with tracks.
"""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta
from typing import Any, Literal

from sqlmodel import Session

from backend.models.knowledge.entities import Entity
from backend.models.knowledge.entity_timeseries_observations import (
    EntityTimeSeriesObservation,
)
from backend.modules.ontology.timeseries.catalog import (
    TimeSeriesPropertySummary,
    list_direct_observations_by_entity,
    list_entity_timeseries_refs,
    summarize_timeseries_refs,
    summarize_timeseries_sources,
)
from backend.modules.ontology.timeseries.definitions import (
    defined_timeseries_property,
    timeseries_property_not_found,
)
from backend.modules.ontology.timeseries.observations import (
    direct_observation_value_type,
    list_direct_observation_points,
    list_direct_observations,
)
from backend.modules.ontology.timeseries.query import (
    query_timeseries_datatable as query_datatable,
)
from backend.modules.ontology.timeseries.resolution_sources import source_owners
from backend.modules.ontology.timeseries.service_datatable import read_ref_batch
from backend.modules.ontology.timeseries.service_single import _read_single_ref
from backend.modules.ontology.timeseries.service_types import TimeSeriesRead
from backend.modules.ontology.timeseries.sql import (
    TimeSeriesReadError,
    naive_utc_bound,
)

Granularity = Literal["raw", "minute", "hour", "day", "month", "year"]

GRANULARITY_BUCKETS: dict[Granularity, str] = {
    "minute": "INTERVAL 1 MINUTE",
    "hour": "INTERVAL 1 HOUR",
    "day": "INTERVAL 1 DAY",
    "month": "INTERVAL 1 MONTH",
    "year": "INTERVAL 1 YEAR",
}

# Cap on (end - start), scaled by row cost at the requested granularity.
MAX_QUERY_SPAN: dict[Granularity, timedelta] = {
    "raw": timedelta(days=365 * 10),
    "minute": timedelta(days=365 * 10),
    "hour": timedelta(days=365 * 10),
    "day": timedelta(days=365 * 50),
    "month": timedelta(days=365 * 200),
    "year": timedelta(days=365 * 200),
}

# A batch is deliberately bounded: one malformed/very wide source cannot make
# the generated UNION statement or its result payload grow with ref count.
MERGED_REF_BATCH_SIZE = 32


def read_entity_timeseries(
    session: Session,
    *,
    entity: Entity,
    property_name: str,
    tenant_id: uuid.UUID | None,
    start: datetime,
    end: datetime,
    granularity: Granularity = "raw",
    limit: int,
    source_ref_id: uuid.UUID | None = None,
    materialization_run_id: uuid.UUID | None = None,
    transaction_id: uuid.UUID | None = None,
) -> TimeSeriesRead:
    """Read one entity property's timeline from its backing DataTable."""
    if start > end:
        raise TimeSeriesReadError("bad_request", "start must be <= end.")
    max_span = MAX_QUERY_SPAN[granularity]
    if (end - start) > max_span:
        raise TimeSeriesReadError(
            "bad_request",
            f"requested span exceeds the {max_span.days}-day cap for "
            f"granularity {granularity!r}; narrow the range or coarsen the granularity.",
        )

    if any(value is not None for value in (source_ref_id, materialization_run_id, transaction_id)):
        if source_ref_id is None or materialization_run_id is None or transaction_id is None:
            raise TimeSeriesReadError(
                "bad_request", "An evidence timeline requires all three source pins."
            )
        from backend.modules.ontology.timeseries.provenance import pinned_timeline_ref

        pinned_ref = pinned_timeline_ref(
            session,
            entity=entity,
            property_name=property_name,
            source_ref_id=source_ref_id,
            materialization_run_id=materialization_run_id,
            transaction_id=transaction_id,
        )
        return _read_single_ref(
            session,
            ref=pinned_ref,
            start=start,
            end=end,
            granularity=granularity,
            limit=limit,
            transaction_id=transaction_id,
        )

    # Every source lookup below needs the same resolution membership, which is
    # one of the heaviest statements of this read; resolve it once.
    owners = source_owners(
        session, entity_ids=[entity.id], project_id=entity.project_id, tenant_id=tenant_id
    )
    refs = list_entity_timeseries_refs(
        session,
        entity_ids=[entity.id],
        project_id=entity.project_id,
        tenant_id=tenant_id,
        property_names=[property_name],
        owners=owners,
    ).get(entity.id, [])
    if granularity != "raw":
        from backend.modules.ontology.timeseries.source_ref_access import admitted_property_refs

        refs = admitted_property_refs(
            session, project_id=entity.project_id, refs_by_owner={entity.id: refs},
            operation="aggregate",
        )[entity.id]
    if granularity == "raw":
        observations = list_direct_observations(
            session,
            entity_ids=[entity.id],
            tenant_id=tenant_id,
            property_name=property_name,
            start=start,
            end=end,
            limit=limit + 1,
            owners=owners,
        )
        direct_points: list[dict[str, Any]] | None = None
        direct_value_type: str | None = None
    else:
        direct_type = direct_observation_value_type(
            session,
            entity_id=entity.id,
            tenant_id=tenant_id,
            property_name=property_name,
            owners=owners,
        )
        observations = []
        direct_points = (
            list_direct_observation_points(
                session,
                entity_id=entity.id,
                tenant_id=tenant_id,
                property_name=property_name,
                start=start,
                end=end,
                value_type=direct_type,
                granularity=granularity,
                limit=limit,
                owners=owners,
            )
            if direct_type is not None
            else []
        )
        direct_value_type = direct_type
    if not refs and not observations and not direct_points:
        return _read_empty_series(
            session,
            entity=entity,
            property_name=property_name,
            tenant_id=tenant_id,
            start=start,
            end=end,
            granularity=granularity,
        )
    if not refs:
        return _read_direct_series(
            entity=entity,
            observations=observations,
            property_name=property_name,
            start=start,
            end=end,
            granularity=granularity,
            limit=limit,
            direct_points=direct_points,
            direct_value_type=direct_value_type,
        )
    if len(refs) > 1 or observations or direct_points:
        result = _read_merged_series(
            session,
            entity=entity,
            refs=refs,
            property_name=property_name,
            start=start,
            end=end,
            granularity=granularity,
            limit=limit,
            observations=observations,
            direct_points=direct_points,
            direct_value_type=direct_value_type,
        )
    else:
        result = _read_single_ref(
            session, ref=refs[0], start=start, end=end, granularity=granularity, limit=limit
        )
    from backend.modules.ontology.timeseries.source_ref_access import assert_refs_current

    scoped = {entity.id: refs}
    assert_refs_current(
        session, project_id=entity.project_id, original=scoped, admitted=scoped,
        operation="read" if granularity == "raw" else "aggregate",
    )
    return result


def _read_empty_series(
    session: Session,
    *,
    entity: Entity,
    property_name: str,
    tenant_id: uuid.UUID | None,
    start: datetime,
    end: datetime,
    granularity: Granularity,
) -> TimeSeriesRead:
    """An entity with no history for a defined property has an empty series.

    Only a name that is not a time-series property of the entity's type is
    not found. The detail matches the route's policy denial, so a caller
    cannot tell a hidden property from a missing one by the message.
    """
    definition = defined_timeseries_property(
        session, entity=entity, property_name=property_name, tenant_id=tenant_id
    )
    if definition is None:
        raise TimeSeriesReadError("not_found", timeseries_property_not_found(property_name))
    return TimeSeriesRead(
        entity_id=entity.id,
        property_name=property_name,
        datatable_id=None,
        timestamp_column=None,
        value_column=None,
        source_kind=definition.source_kind,
        value_type=definition.value_type,
        granularity=granularity,
        start=start,
        end=end,
        point_count=0,
        truncated=False,
        points=[],
    )


def _read_ref_batch(
    session: Session,
    *,
    refs: list[Any],
    start: datetime,
    end: datetime,
    granularity: Granularity,
    limit: int,
) -> tuple[list[dict[str, Any]], bool]:
    return read_ref_batch(
        session,
        refs=refs,
        start=start,
        end=end,
        granularity=granularity,
        limit=limit,
        granularity_buckets=GRANULARITY_BUCKETS,
        query_datatable=query_datatable,
        coerce_value=_coerce_value,
    )


def _read_merged_series(
    session: Session,
    *,
    entity: Entity,
    refs: list[Any],
    property_name: str,
    start: datetime,
    end: datetime,
    granularity: Granularity,
    limit: int,
    observations: list[EntityTimeSeriesObservation] | None = None,
    direct_points: list[dict[str, Any]] | None = None,
    direct_value_type: str | None = None,
) -> TimeSeriesRead:
    """Union several source refs into one timeline for a merged entity.

    Each ref is read with the same bounds and granularity, then the points
    are interleaved by timestamp. Ties keep the first ref's value rather
    than inventing an aggregate: the caller asked for this entity's history,
    and silently averaging two sources would fabricate a number that no
    source reported.
    """
    points: list[dict[str, Any]] = []
    truncated = False
    compatible: dict[tuple[uuid.UUID, str, str], list[Any]] = {}
    for ref in refs:
        compatible.setdefault((ref.datatable_id, ref.timestamp_column, ref.value_type), []).append(
            ref
        )
    for compatible_refs in compatible.values():
        for batch_start in range(0, len(compatible_refs), MERGED_REF_BATCH_SIZE):
            batch_points, batch_truncated = _read_ref_batch(
                session,
                refs=compatible_refs[batch_start : batch_start + MERGED_REF_BATCH_SIZE],
                start=start,
                end=end,
                granularity=granularity,
                limit=limit,
            )
            points.extend(batch_points)
            truncated = truncated or batch_truncated
            points.sort(
                key=lambda point: (
                    naive_utc_bound(point["timestamp"]), point.get("source_ref_id", "")
                )
            )
            if len(points) > limit + 1:
                points = points[: limit + 1]
    direct = observations or []
    if direct or direct_points:
        direct_read = _read_direct_series(
            entity=entity,
            observations=direct,
            property_name=property_name,
            start=start,
            end=end,
            granularity=granularity,
            limit=limit,
            direct_points=direct_points,
            direct_value_type=direct_value_type,
        )
        points.extend(direct_read.points)
        truncated = truncated or direct_read.truncated
    points.sort(key=lambda point: naive_utc_bound(point["timestamp"]))
    if len(points) > limit:
        points = points[:limit]
        truncated = True
    first = refs[0]
    return TimeSeriesRead(
        entity_id=entity.id,
        property_name=property_name,
        datatable_id=first.datatable_id,
        timestamp_column=first.timestamp_column,
        value_column=first.value_column,
        source_kind="mixed" if direct or direct_points else "datatable",
        value_type=first.value_type,
        granularity=granularity,
        start=start,
        end=end,
        point_count=len(points),
        truncated=truncated,
        points=points,
    )


def _read_direct_series(
    *,
    entity: Entity,
    observations: list[EntityTimeSeriesObservation],
    property_name: str,
    start: datetime,
    end: datetime,
    granularity: Granularity,
    limit: int,
    direct_points: list[dict[str, Any]] | None = None,
    direct_value_type: str | None = None,
) -> TimeSeriesRead:
    value_type = direct_value_type or (observations[0].value_type if observations else "number")
    if direct_points is not None:
        points = [
            {**point, "value": _coerce_value(point.get("value"), value_type)}
            for point in direct_points
        ]
    else:
        points = [
            {
                "timestamp": row.valid_from or row.observed_at,
                "value": _coerce_value(row.value, value_type),
                "observed_at": row.observed_at,
                "valid_from": row.valid_from,
                "valid_to": row.valid_to,
                "observation_id": row.id,
            }
            for row in observations
        ]
        if granularity != "raw":
            points = _bucket_direct_points(points, granularity=granularity, value_type=value_type)
    truncated = len(points) > limit
    points = points[:limit]
    return TimeSeriesRead(
        entity_id=entity.id,
        property_name=property_name,
        datatable_id=None,
        timestamp_column=None,
        value_column=None,
        source_kind="direct",
        value_type=value_type,
        granularity=granularity,
        start=start,
        end=end,
        point_count=len(points),
        truncated=truncated,
        points=points,
    )


def _bucket_direct_points(
    points: list[dict[str, Any]],
    *,
    granularity: Granularity,
    value_type: str,
) -> list[dict[str, Any]]:
    grouped: dict[datetime, list[Any]] = {}
    for point in points:
        timestamp = point["timestamp"]
        if granularity == "minute":
            bucket = timestamp.replace(second=0, microsecond=0)
        elif granularity == "hour":
            bucket = timestamp.replace(minute=0, second=0, microsecond=0)
        elif granularity == "day":
            bucket = timestamp.replace(hour=0, minute=0, second=0, microsecond=0)
        elif granularity == "month":
            bucket = timestamp.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
        else:
            bucket = timestamp.replace(month=1, day=1, hour=0, minute=0, second=0, microsecond=0)
        grouped.setdefault(bucket, []).append(point["value"])
    result: list[dict[str, Any]] = []
    for timestamp, values in sorted(grouped.items()):
        non_null = [value for value in values if value is not None]
        value = (
            sum(float(item) for item in non_null) / len(non_null)
            if value_type == "number" and non_null
            else (non_null[-1] if non_null else None)
        )
        result.append({"timestamp": timestamp, "value": value})
    return result


def _coerce_value(value: Any, value_type: str) -> Any:
    """Coerce a DuckDB cell into a JSON-serializable shape.

    Numeric columns can come back as ``Decimal`` (rejected by the JSON
    encoder); booleans subclass int so they branch first; strings pass
    through; datetimes serialize downstream.
    """
    if value is None:
        return None
    if value_type == "number":
        if isinstance(value, bool):
            return value
        try:
            return float(value)
        except (TypeError, ValueError):
            return None
    if value_type == "boolean":
        return bool(value)
    if value_type == "string":
        return str(value)
    return value


__all__ = [
    "Granularity",
    "TimeSeriesPropertySummary",
    "TimeSeriesRead",
    "list_direct_observations_by_entity",
    "list_entity_timeseries_refs",
    "read_entity_timeseries",
    "summarize_timeseries_refs",
    "summarize_timeseries_sources",
]
