"""Resolve every time-series property on an entity at one valid-time instant."""

from __future__ import annotations

import uuid
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any

from sqlmodel import Session

from backend.models.knowledge.entities import Entity
from backend.models.knowledge.entity_timeseries_observations import (
    EntityTimeSeriesObservation,
)
from backend.models.tables.data_tables import DataTable
from backend.models.tables.tabular_ontology import EntityTimeSeriesPropertyRef
from backend.modules.ontology.timeseries.cache_read import CachedSeries, load_cached_series
from backend.modules.ontology.timeseries.native_geo_series import latest_report_value
from backend.modules.ontology.timeseries.observations import list_direct_observations
from backend.modules.ontology.timeseries.query import (
    query_timeseries_datatable as query_datatable,
)
from backend.modules.ontology.timeseries.read_inputs import TimeSeriesEntity, TimeSeriesReadInputs
from backend.modules.ontology.timeseries.service import (
    _coerce_value,
    list_entity_timeseries_refs,
)
from backend.modules.ontology.timeseries.snapshot_cache_read import load_cached_snapshots
from backend.modules.ontology.timeseries.sql import (
    TimeSeriesReadError,
    naive_utc_bound,
    safe_identifier,
    timestamp_expression,
)


@dataclass(frozen=True)
class TimeSeriesSnapshotValue:
    property_name: str
    value_type: str
    value: Any
    observed_at: datetime | None
    first_observed_at: datetime | None
    last_observed_at: datetime | None
    has_open_ended_interval: bool
    source_count: int


@dataclass(frozen=True)
class EntityTimeSeriesSnapshot:
    entity_id: uuid.UUID
    as_of: datetime
    values: list[TimeSeriesSnapshotValue]


@dataclass(frozen=True)
class _RefSnapshot:
    value: Any
    observed_at: datetime | None
    first_observed_at: datetime | None
    last_observed_at: datetime | None
    has_open_ended_interval: bool = False


def read_entity_timeseries_snapshot(
    session: Session,
    *,
    entity: Entity,
    tenant_id: uuid.UUID | None,
    as_of: datetime,
) -> EntityTimeSeriesSnapshot:
    """Return the latest observation at or before ``as_of`` for every property."""

    return read_entities_timeseries_snapshot(
        session, entities=[entity], tenant_id=tenant_id, as_of=as_of
    )[0]


def read_entities_timeseries_snapshot(
    session: Session,
    *,
    entities: Sequence[TimeSeriesEntity],
    tenant_id: uuid.UUID | None,
    as_of: datetime,
    property_names: frozenset[str] | None = None,
    read_inputs: TimeSeriesReadInputs | None = None,
    captured_refs: dict[uuid.UUID, list[EntityTimeSeriesPropertyRef]] | None = None,
    before_refs_read: Callable[[dict[uuid.UUID, list[EntityTimeSeriesPropertyRef]]], None]
    | None = None,
) -> list[EntityTimeSeriesSnapshot]:
    """Snapshots for many entities with one catalog load and one scan per table.

    Refs that read the same DataTable through the same timestamp column and
    identity columns are answered by a single DuckDB query keyed on the
    identity tuple, so a 500-entity batch over one box-score table is one
    scan, not 500. ``property_names`` restricts the result to those
    timelines; None keeps every visible one.
    """

    if not entities:
        return []
    if read_inputs is not None:
        read_inputs.validate(session, entities, tenant_id, property_names)
    entity_ids = [entity.id for entity in entities]
    ids_by_project: dict[uuid.UUID, list[uuid.UUID]] = {}
    for entity in entities:
        ids_by_project.setdefault(entity.project_id, []).append(entity.id)
    refs_by_entity: dict[uuid.UUID, list[EntityTimeSeriesPropertyRef]] = (
        read_inputs.refs_by_entity if read_inputs is not None else {}
    )
    for project_id, scoped_ids in () if read_inputs is not None else ids_by_project.items():
        refs_by_entity.update(
            list_entity_timeseries_refs(
                session,
                entity_ids=scoped_ids,
                project_id=project_id,
                tenant_id=tenant_id,
                property_names=property_names,
            )
        )
    if before_refs_read is not None:
        before_refs_read(refs_by_entity)
    direct_by_entity: dict[uuid.UUID, list[EntityTimeSeriesObservation]] = {}
    for observation in list_direct_observations(
        session, entity_ids=entity_ids, tenant_id=tenant_id, property_names=property_names
    ):
        direct_by_entity.setdefault(observation.entity_id, []).append(observation)
    refs_by_property: dict[uuid.UUID, dict[str, list[EntityTimeSeriesPropertyRef]]] = {}
    for entity in entities:
        by_property: dict[str, list[EntityTimeSeriesPropertyRef]] = {}
        for ref in refs_by_entity.get(entity.id, []):
            if ref.project_id == entity.project_id and _wanted(ref.property_name, property_names):
                by_property.setdefault(ref.property_name, []).append(ref)
        refs_by_property[entity.id] = by_property
    snapshots_by_ref = _read_ref_groups(
        session,
        refs=[
            ref
            for by_property in refs_by_property.values()
            for property_refs in by_property.values()
            for ref in property_refs
        ],
        as_of=as_of,
        cached=(
            read_inputs.cached
            if read_inputs is not None and not read_inputs.history_windowed
            else None
        ),
    )
    snapshots: list[EntityTimeSeriesSnapshot] = []
    for entity in entities:
        direct_by_property: dict[str, list[EntityTimeSeriesObservation]] = {}
        for observation in direct_by_entity.get(entity.id, []):
            if observation.project_id == entity.project_id and _wanted(
                observation.property_name, property_names
            ):
                direct_by_property.setdefault(observation.property_name, []).append(observation)
        snapshots.append(
            EntityTimeSeriesSnapshot(
                entity_id=entity.id,
                as_of=as_of,
                values=_snapshot_values(
                    refs_by_property[entity.id], direct_by_property, snapshots_by_ref, as_of=as_of
                ),
            )
        )
    from backend.modules.ontology.timeseries.source_ref_access import assert_refs_current

    for project_id, scoped_ids in ids_by_project.items():
        scoped = {owner: refs_by_entity.get(owner, []) for owner in scoped_ids}
        assert_refs_current(
            session, project_id=project_id, original=scoped, admitted=scoped, operation="read"
        )
    if captured_refs is not None:
        captured_refs.update(refs_by_entity)
    return snapshots


def _wanted(property_name: str, property_names: frozenset[str] | None) -> bool:
    return property_names is None or property_name in property_names


def _snapshot_values(
    by_property: dict[str, list[EntityTimeSeriesPropertyRef]],
    direct_by_property: dict[str, list[EntityTimeSeriesObservation]],
    snapshots_by_ref: dict[uuid.UUID, _RefSnapshot],
    *,
    as_of: datetime,
) -> list[TimeSeriesSnapshotValue]:
    values: list[TimeSeriesSnapshotValue] = []
    property_names = sorted(set(by_property) | set(direct_by_property))
    for property_name in property_names:
        property_refs = by_property.get(property_name, [])
        candidates = [
            snapshots_by_ref[ref.id] for ref in sorted(property_refs, key=lambda item: str(item.id))
        ]
        direct_rows = direct_by_property.get(property_name, [])
        direct_snapshot = _direct_snapshot(direct_rows, as_of=as_of)
        if direct_snapshot is not None:
            candidates.append(direct_snapshot)
        observed_candidates = [
            candidate for candidate in candidates if candidate.observed_at is not None
        ]
        observed_at: datetime | None = None
        value: Any = None
        if observed_candidates:
            latest = max(
                observed_candidates,
                key=lambda candidate: _timestamp_order_key(candidate.observed_at),
            )
            observed_at = latest.observed_at
            value = latest.value
        first_observed_at = _minimum_timestamp(
            candidate.first_observed_at for candidate in candidates
        )
        last_observed_at = _maximum_timestamp(
            candidate.last_observed_at for candidate in candidates
        )
        values.append(
            TimeSeriesSnapshotValue(
                property_name=property_name,
                value_type=(
                    property_refs[0].value_type if property_refs else direct_rows[0].value_type
                ),
                value=value,
                observed_at=observed_at,
                first_observed_at=first_observed_at,
                last_observed_at=last_observed_at,
                has_open_ended_interval=any(
                    candidate.has_open_ended_interval for candidate in candidates
                ),
                source_count=len(property_refs) + int(bool(direct_rows)),
            )
        )
    return values


def _direct_snapshot(
    rows: list[EntityTimeSeriesObservation],
    *,
    as_of: datetime,
) -> _RefSnapshot | None:
    if not rows:
        return None
    effective = [(row, row.valid_from or row.observed_at) for row in rows]
    active = [
        (row, timestamp)
        for row, timestamp in effective
        if _timestamp_order_key(timestamp) <= _timestamp_order_key(as_of)
        and (
            row.valid_to is None
            or _timestamp_order_key(as_of) <= _timestamp_order_key(row.valid_to)
        )
    ]
    latest_at = (
        max((timestamp for _row, timestamp in active), key=_timestamp_order_key) if active else None
    )
    at_latest = [
        row
        for row, timestamp in active
        if latest_at is not None
        and _timestamp_order_key(timestamp) == _timestamp_order_key(latest_at)
    ]
    timestamps = [timestamp for _row, timestamp in effective]
    return _RefSnapshot(
        value=latest_report_value(at_latest),
        observed_at=latest_at,
        first_observed_at=_minimum_timestamp(timestamps),
        last_observed_at=_maximum_timestamp(timestamps),
        has_open_ended_interval=any(
            row.valid_from is not None and row.valid_to is None for row in rows
        ),
    )


def _scan_key(ref: EntityTimeSeriesPropertyRef) -> tuple[Any, ...]:
    """Refs sharing a scan: same table, timestamp column and identity columns."""

    return (
        ref.datatable_id,
        ref.timestamp_column,
        tuple(sorted((ref.identity_filter or {}).keys())),
    )


def _identity_tuple(ref: EntityTimeSeriesPropertyRef) -> tuple[Any, ...]:
    return tuple(value for _column, value in sorted((ref.identity_filter or {}).items()))


def _read_ref_groups(
    session: Session,
    *,
    refs: list[EntityTimeSeriesPropertyRef],
    as_of: datetime,
    cached: dict[uuid.UUID, CachedSeries] | None = None,
) -> dict[uuid.UUID, _RefSnapshot]:
    """Answer from the packed cache where it exists, scan the source otherwise.

    Resolving a ref by scanning costs the whole source table -- the identity
    filter prunes nothing, because the parquet is ordered by observation time
    -- which put a 121-property profile at ~11 s. A cached ref is a bisect
    into a stored array instead.

    A miss falls through to the scan rather than failing, so a mapping that
    has not been backfilled is slow, never wrong.
    """

    snapshots: dict[uuid.UUID, _RefSnapshot] = {}
    if cached is None:
        scalar = load_cached_snapshots(session, refs=refs, as_of=as_of)
        for ref_id, point in scalar.items():
            snapshots[ref_id] = _RefSnapshot(
                value=point.value,
                observed_at=point.observed_at,
                first_observed_at=point.first_observed_at,
                last_observed_at=point.last_observed_at,
            )
        missing = [ref for ref in refs if ref.id not in snapshots]
        cached = load_cached_series(session, refs=missing) if missing else {}
    for ref_id, series in cached.items():
        value, observed_at = series.at(as_of)
        snapshots[ref_id] = _RefSnapshot(
            value=value,
            observed_at=observed_at,
            first_observed_at=series.first_observed_at,
            last_observed_at=series.last_observed_at,
        )
    uncached = [ref for ref in refs if ref.id not in snapshots]
    groups: dict[tuple[Any, ...], list[EntityTimeSeriesPropertyRef]] = {}
    for ref in sorted(uncached, key=lambda item: str(item.id)):
        groups.setdefault(_scan_key(ref), []).append(ref)
    for group in groups.values():
        snapshots.update(_read_ref_group(session, refs=group, as_of=as_of))
    return snapshots


def _read_ref_group(
    session: Session,
    *,
    refs: list[EntityTimeSeriesPropertyRef],
    as_of: datetime,
) -> dict[uuid.UUID, _RefSnapshot]:
    """One scan for every ref that shares a table, timestamp and identity columns.

    The identity tuple partitions the scan: each partition's latest row at or
    before ``as_of`` and its first/last timestamps come back in one result,
    then map back to the refs that asked for that identity.
    """

    if not refs:
        return {}
    first_ref = refs[0]
    datatable = session.get(DataTable, first_ref.datatable_id)
    if datatable is None or datatable.archived_at is not None:
        raise TimeSeriesReadError(
            "gone",
            "The DataTable backing this time-series property is gone.",
        )
    if any(
        _scan_key(ref) != _scan_key(first_ref) or datatable.project_id != ref.project_id
        for ref in refs
    ):
        raise TimeSeriesReadError(
            "gone",
            "The grouped time-series refs do not share one valid source context.",
        )
    timestamp_column = safe_identifier(first_ref.timestamp_column, kind="timestamp column")
    identity_columns = [
        safe_identifier(column, kind="identity column")
        for column in sorted((first_ref.identity_filter or {}).keys())
    ]
    value_columns: list[str] = []
    for ref in refs:
        column = safe_identifier(ref.value_column, kind="value column")
        if column not in value_columns:
            value_columns.append(column)
    identities = sorted({_identity_tuple(ref) for ref in refs}, key=str)
    timestamp_sql = timestamp_expression(datatable, timestamp_column)
    key_select = ", ".join(
        f"dt.{column} AS key_{index}" for index, column in enumerate(identity_columns)
    )
    key_names = ", ".join(f"key_{index}" for index in range(len(identity_columns)))
    value_select = ", ".join(
        f"dt.{column} AS value_{index}" for index, column in enumerate(value_columns)
    )
    params: list[Any] = []
    if identity_columns:
        # (col_0, col_1) IN ((?, ?), (?, ?)); NULL identity values match IS NULL.
        alternatives: list[str] = []
        for identity in identities:
            clauses = []
            for column, value in zip(identity_columns, identity, strict=True):
                if value is None:
                    clauses.append(f"dt.{column} IS NULL")
                else:
                    clauses.append(f"dt.{column} = ?")
                    params.append(value)
            alternatives.append("(" + " AND ".join(clauses) + ")")
        source_where = "WHERE " + " OR ".join(alternatives)
        partition = f"PARTITION BY {key_names}"
        group_by = f"GROUP BY {key_names}"
        join_on = " AND ".join(
            f"bounds.key_{index} IS NOT DISTINCT FROM latest.key_{index}"
            for index in range(len(identity_columns))
        )
        bound_keys = (
            ", ".join(f"bounds.key_{index}" for index in range(len(identity_columns))) + ", "
        )
    else:
        source_where = ""
        partition = ""
        group_by = ""
        join_on = "TRUE"
        bound_keys = ""
    params.append(naive_utc_bound(as_of))
    selected = ", ".join([key_select, value_select] if key_select else [value_select])
    latest_values = ", ".join(f"latest.value_{index}" for index in range(len(value_columns)))
    # Every interpolated identifier is produced by the strict validators above;
    # all data values remain bound.
    sql = (
        "WITH source AS ("  # nosec B608
        f"SELECT {timestamp_sql} AS ts, {selected} FROM dt {source_where}"
        "), bounds AS ("
        f"SELECT {key_names + ', ' if key_names else ''}min(ts) AS first_ts, max(ts) AS last_ts "
        f"FROM source {group_by}"
        "), ranked AS ("
        f"SELECT *, row_number() OVER ({partition} ORDER BY ts DESC) AS rn "
        "FROM source WHERE ts <= ?"
        "), latest AS (SELECT * FROM ranked WHERE rn = 1) "
        f"SELECT {bound_keys}bounds.first_ts, bounds.last_ts, latest.ts, {latest_values} "
        f"FROM bounds LEFT JOIN latest ON {join_on}"
    )
    # Project the scan to the columns this SQL names. Without it the read
    # path decodes every column of every active file -- 134 columns on the
    # box-score table -- to answer a question about three of them.
    result = query_datatable(
        session,
        datatable,
        sql,
        params=params,
        source_columns=list(dict.fromkeys([timestamp_column, *identity_columns, *value_columns])),
    )
    rows_by_identity: dict[tuple[Any, ...], dict[str, Any]] = {}
    for row in result.rows:
        key = tuple(row.get(f"key_{index}") for index in range(len(identity_columns)))
        rows_by_identity[key] = row
    snapshots: dict[uuid.UUID, _RefSnapshot] = {}
    for ref in refs:
        row = rows_by_identity.get(_identity_tuple(ref), {})
        observed_at = row.get("ts")
        value_index = value_columns.index(safe_identifier(ref.value_column, kind="value column"))
        snapshots[ref.id] = _RefSnapshot(
            value=(
                _coerce_value(row.get(f"value_{value_index}"), ref.value_type)
                if observed_at is not None
                else None
            ),
            observed_at=observed_at,
            first_observed_at=row.get("first_ts"),
            last_observed_at=row.get("last_ts"),
        )
    return snapshots


def _minimum_timestamp(values: Iterable[datetime | None]) -> datetime | None:
    present = [value for value in values if value is not None]
    return min(present, key=_timestamp_order_key) if present else None


def _maximum_timestamp(values: Iterable[datetime | None]) -> datetime | None:
    present = [value for value in values if value is not None]
    return max(present, key=_timestamp_order_key) if present else None


def _timestamp_order_key(value: datetime | None) -> datetime:
    if value is None:
        return datetime.min.replace(tzinfo=timezone.utc)
    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc)
