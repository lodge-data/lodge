"""Complete bounded histories for a batch of already-authorized entities."""

from __future__ import annotations

import json
import uuid
from collections import Counter, defaultdict
from datetime import UTC, datetime
from typing import Any

from sqlmodel import Session

from backend.models.knowledge.entities import Entity
from backend.modules.ontology.timeseries.cache_read import load_cached_series
from backend.modules.ontology.timeseries.catalog import list_entity_timeseries_refs
from backend.modules.ontology.timeseries.observations import list_direct_observations
from backend.modules.ontology.timeseries.read_inputs import TimeSeriesReadInputs
from backend.modules.ontology.timeseries.service import (
    MAX_QUERY_SPAN,
    _coerce_value,
    _read_ref_batch,
)
from backend.modules.ontology.timeseries.snapshot import EntityTimeSeriesSnapshot
from backend.modules.ontology.timeseries.sql import TimeSeriesReadError
from backend.modules.permissions.data_access.rules import AccessOperation

MAX_HISTORY_POINTS = 20_000
MAX_HISTORY_SOURCE_READS = 64
_REF_BATCH_SIZE = 32


def read_snapshot_histories(
    session: Session,
    *,
    entities: list[Entity],
    snapshots: list[EntityTimeSeriesSnapshot],
    tenant_id: uuid.UUID | None,
    property_names: frozenset[str],
    start: datetime | None = None,
    end: datetime | None = None,
    max_points: int | None = None,
    read_inputs: TimeSeriesReadInputs | None = None,
    operation: AccessOperation = "read",
) -> dict[uuid.UUID, dict[str, list[dict[str, Any]]]]:
    """Read complete requested histories with one native and grouped source reads.

    DataTable-backed refs sharing a table, timestamp column, and value type are
    scanned together. Coincident values from merged sources follow the scalar
    reader's deterministic first-source rule and count once toward capacity.
    Capacity failures are explicit; this function never returns a partial timeline.
    """
    max_points = MAX_HISTORY_POINTS if max_points is None else max_points
    if read_inputs is not None:
        read_inputs.validate(session, entities, tenant_id, property_names)
    by_id = {entity.id: entity for entity in entities}
    histories = _empty_histories(snapshots)
    seen_timestamps: dict[tuple[uuid.UUID, str], set[datetime | str]] = defaultdict(set)

    def append_unique(owner_id: uuid.UUID, property_name: str, point: dict[str, Any]) -> bool:
        timestamp = _timestamp_identity(point["timestamp"])
        key = (owner_id, property_name)
        if timestamp in seen_timestamps[key]:
            return False
        seen_timestamps[key].add(timestamp)
        histories[owner_id].setdefault(property_name, []).append(point)
        return True

    rows = list_direct_observations(
        session,
        entity_ids=list(by_id),
        tenant_id=tenant_id,
        property_names=property_names,
        start=start,
        end=end,
        limit=max_points + 1,
        operation=operation,
    )
    if len(rows) > max_points:
        raise _capacity_error()
    total = 0
    for row in rows:
        entity = by_id.get(row.entity_id)
        if entity is None or row.project_id != entity.project_id:
            continue
        histories[row.entity_id].setdefault(row.property_name, []).append(
            {
                "timestamp": row.valid_from or row.observed_at,
                "value": row.value,
                "observed_at": row.observed_at,
                "valid_from": row.valid_from,
                "valid_to": row.valid_to,
            }
        )
        total += 1
    if total > max_points:
        raise _capacity_error()

    refs_by_owner: dict[uuid.UUID, list[Any]] = (
        dict(read_inputs.refs_by_entity) if read_inputs is not None else {}
    )
    ids_by_project: dict[uuid.UUID, list[uuid.UUID]] = defaultdict(list)
    for entity in entities:
        ids_by_project[entity.project_id].append(entity.id)
    for project_id, entity_ids in () if read_inputs is not None else ids_by_project.items():
        refs_by_owner.update(
            list_entity_timeseries_refs(
                session,
                entity_ids=entity_ids,
                project_id=project_id,
                tenant_id=tenant_id,
                property_names=property_names,
            )
        )

    from backend.modules.ontology.timeseries.source_ref_access import (
        admitted_property_refs,
        assert_refs_current,
    )

    original_refs = dict(refs_by_owner)
    if operation != "read":
        source_names = {
            owner: {ref.property_name for ref in refs} for owner, refs in refs_by_owner.items()
        }
        for project_id, entity_ids in ids_by_project.items():
            refs_by_owner.update(
                admitted_property_refs(
                    session,
                    project_id=project_id,
                    refs_by_owner={owner: refs_by_owner.get(owner, []) for owner in entity_ids},
                    operation=operation,
                )
            )
        for owner, names in source_names.items():
            allowed = {ref.property_name for ref in refs_by_owner.get(owner, [])}
            for name in names - allowed:
                if not histories.get(owner, {}).get(name):
                    histories.get(owner, {}).pop(name, None)

    bounds = _snapshot_bounds(snapshots)
    bounds = {
        key: (
            max(lower, _aware_utc(start)) if start else lower,
            min(upper, _aware_utc(end)) if end else upper,
        )
        for key, (lower, upper) in bounds.items()
    }
    requested_refs: dict[uuid.UUID, Any] = {}
    ref_owners: dict[uuid.UUID, list[tuple[uuid.UUID, str]]] = defaultdict(list)
    for owner_id, refs in refs_by_owner.items():
        for ref in refs:
            if (owner_id, ref.property_name) not in bounds:
                continue
            requested_refs[ref.id] = ref
            ref_owners[ref.id].append((owner_id, ref.property_name))
    cached = (
        read_inputs.cached
        if read_inputs is not None
        else load_cached_series(session, refs=list(requested_refs.values()))
    )
    groups: dict[tuple[Any, ...], dict[str, tuple[Any, list[tuple[uuid.UUID, str]]]]] = defaultdict(
        dict
    )
    for ref_id in sorted(ref_owners, key=str):
        owners = ref_owners[ref_id]
        ref = requested_refs[ref_id]
        cached_series = cached.get(ref.id)
        if cached_series is not None:
            for owner_id, property_name in owners:
                start, end = bounds[(owner_id, property_name)]
                start_naive = start.astimezone(UTC).replace(tzinfo=None)
                end_naive = end.astimezone(UTC).replace(tzinfo=None)
                for observed_at, value in zip(
                    cached_series.observed_at,
                    cached_series.values,
                    strict=True,
                ):
                    if observed_at < start_naive or observed_at > end_naive:
                        continue
                    if append_unique(
                        owner_id,
                        property_name,
                        {
                            "timestamp": observed_at,
                            "value": _coerce_value(value, ref.value_type),
                            "source_ref_id": str(ref_id),
                        },
                    ):
                        total += 1
                        if total > max_points:
                            raise _capacity_error()
            continue
        group = groups[(ref.datatable_id, ref.timestamp_column, ref.value_type)]
        group[str(ref_id)] = (ref, owners)

    source_reads = 0
    for grouped_refs in groups.values():
        refs = [grouped_refs[key] for key in sorted(grouped_refs)]
        for batch_start in range(0, len(refs), _REF_BATCH_SIZE):
            batch = refs[batch_start : batch_start + _REF_BATCH_SIZE]
            batch_owners = {str(ref.id): owners for ref, owners in batch}
            all_owners = [owner for _ref, owners in batch for owner in owners]
            start = min(bounds[owner][0] for owner in all_owners)
            end = max(bounds[owner][1] for owner in all_owners)
            seen: Counter[str] = Counter()
            while start <= end:
                source_reads += 1
                if source_reads > MAX_HISTORY_SOURCE_READS:
                    raise _capacity_error()
                stop = min(end, start + MAX_QUERY_SPAN["raw"])
                points, truncated = _read_ref_batch(
                    session,
                    refs=[ref for ref, _owners in batch],
                    start=start,
                    end=stop,
                    granularity="raw",
                    limit=max_points,
                )
                if truncated:
                    raise _capacity_error()
                counts: Counter[str] = Counter()
                for point in points:
                    key = json.dumps(point, sort_keys=True, default=str)
                    counts[key] += 1
                    if counts[key] <= seen[key]:
                        continue
                    point_owners = batch_owners.get(str(point.get("source_ref_id")))
                    if not point_owners:
                        continue
                    for owner_id, property_name in point_owners:
                        if append_unique(owner_id, property_name, point):
                            total += 1
                            if total > max_points:
                                raise _capacity_error()
                seen |= counts
                if stop == end:
                    break
                start = stop

    for entity_histories in histories.values():
        for points in entity_histories.values():
            points.sort(key=lambda point: point["timestamp"])
    for project_id, entity_ids in ids_by_project.items():
        assert_refs_current(
            session,
            project_id=project_id,
            original={owner: original_refs.get(owner, []) for owner in entity_ids},
            admitted={owner: refs_by_owner.get(owner, []) for owner in entity_ids},
            operation=operation,
        )
    return histories


def _empty_histories(
    snapshots: list[EntityTimeSeriesSnapshot],
) -> dict[uuid.UUID, dict[str, list[dict[str, Any]]]]:
    return {
        snapshot.entity_id: {value.property_name: [] for value in snapshot.values}
        for snapshot in snapshots
    }


def _snapshot_bounds(
    snapshots: list[EntityTimeSeriesSnapshot],
) -> dict[tuple[uuid.UUID, str], tuple[datetime, datetime]]:
    bounds: dict[tuple[uuid.UUID, str], tuple[datetime, datetime]] = {}
    for snapshot in snapshots:
        for value in snapshot.values:
            if value.first_observed_at is None or value.last_observed_at is None:
                continue
            bounds[(snapshot.entity_id, value.property_name)] = (
                _aware_utc(value.first_observed_at),
                _aware_utc(value.last_observed_at),
            )
    return bounds


def _aware_utc(value: datetime) -> datetime:
    return value.replace(tzinfo=UTC) if value.tzinfo is None else value.astimezone(UTC)


def _timestamp_identity(value: Any) -> datetime | str:
    return _aware_utc(value) if isinstance(value, datetime) else str(value)


def _capacity_error() -> TimeSeriesReadError:
    return TimeSeriesReadError(
        "bad_request",
        "Complete histories exceed this batch's read capacity; "
        "request fewer entities or properties.",
    )
