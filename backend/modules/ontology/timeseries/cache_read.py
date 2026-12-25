"""Resolve time-series refs from the packed cache instead of the source scan.

A ref is a pointer into a DataTable, and resolving it means scanning that
table: the identity filter cannot prune, because the parquet is written in
observation order, so every row group matches every entity. An
entity profile with many such properties spent seconds there. The same answer
out of ``entity_timeseries_cache`` takes about a millisecond.

Cached rows hold the series as parallel arrays sorted ascending by
``observed_at``, so "the value at or before ``as_of``" is a bisect rather than
a scan, and the whole entity arrives in one index range scan.

A miss is not an error. Refs with no cached row are handed back to the caller
so the existing DuckDB path can answer them, which keeps the cache a pure
accelerator: an unbackfilled mapping is slow, never wrong.
"""

from __future__ import annotations

import json
import uuid
from bisect import bisect_left, bisect_right
from dataclasses import dataclass, replace
from datetime import datetime, timezone
from typing import Any, cast

from sqlalchemy import and_, bindparam, func, or_, select, true
from sqlalchemy.dialects.postgresql import ARRAY, UUID
from sqlalchemy.engine import Row
from sqlalchemy.orm import aliased
from sqlmodel import Session, col

from backend.core.ontology.branch_visibility import owned_by_label_clause, same_owner_clause
from backend.models.tables.data_tables import DataTable
from backend.models.tables.tabular_ontology import (
    EntityTimeSeriesCache,
    EntityTimeSeriesPropertyRef,
)
from backend.models.tables.tabular_timeseries_sources import (
    EntityTimeSeriesPropertyDefinition,
    EntityTimeSeriesSourceRef,
)
from backend.modules.ontology.timeseries.cache_freshness import cache_freshness_clause

#: Which array a value_type was packed into.
_VALUE_COLUMN = {
    "number": "value_number",
    "string": "value_string",
    "boolean": "value_boolean",
    "datetime": "value_datetime",
}


@dataclass(frozen=True)
class CachedSeries:
    """One ref's observations, ascending by observed_at."""

    ref_id: uuid.UUID
    entity_id: uuid.UUID
    property_name: str
    value_type: str
    observed_at: list[datetime]
    values: list[Any]
    complete_first_observed_at: datetime | None = None
    complete_last_observed_at: datetime | None = None

    def at(self, as_of: datetime) -> tuple[Any, datetime | None]:
        """Latest (value, observed_at) at or before ``as_of``.

        Bisect rather than scan: the arrays are stored sorted, which is the
        whole reason a point-in-time read is cheap.
        """
        if not self.observed_at:
            return None, None
        index = bisect_right(self.observed_at, _naive_utc(as_of))
        if index == 0:
            return None, None
        return self.values[index - 1], self.observed_at[index - 1]

    @property
    def first_observed_at(self) -> datetime | None:
        return (
            self.complete_first_observed_at
            if self.complete_first_observed_at is not None
            else self.observed_at[0]
            if self.observed_at
            else None
        )

    @property
    def last_observed_at(self) -> datetime | None:
        return (
            self.complete_last_observed_at
            if self.complete_last_observed_at is not None
            else self.observed_at[-1]
            if self.observed_at
            else None
        )


def _naive_utc(value: datetime) -> datetime:
    """Compare in the frame the arrays are stored in.

    ``observed_at`` is a naive UTC timestamp array, mirroring the DuckDB read
    path. Bisecting it with an aware datetime raises; bisecting with a value
    shifted by the server's offset silently returns the wrong observation.
    """
    if value.tzinfo is None:
        return value
    return value.astimezone(timezone.utc).replace(tzinfo=None)


def load_cached_series(
    session: Session,
    *,
    refs: list[EntityTimeSeriesPropertyRef],
) -> dict[uuid.UUID, CachedSeries]:
    """Cached series for whichever of ``refs`` have one, keyed by ref id."""

    if not refs:
        return {}
    wanted = list(dict.fromkeys(ref.id for ref in refs))
    wanted_ids = bindparam(
        "timeseries_cache_ref_ids", value=wanted, type_=ARRAY(UUID(as_uuid=True))
    )
    legacy = EntityTimeSeriesPropertyRef
    source = EntityTimeSeriesSourceRef
    wanted_rows = select(func.unnest(wanted_ids).label("ref_id")).subquery("wanted_refs")
    # Keep each lookup parameterized by one requested ID. A batch-wide OR/ANY
    # can choose a parallel bitmap plan over the packed history table instead.
    # OFFSET 0 prevents flattening this lookup; it does not limit its results.
    # Separate index probes avoid building a bitmap OR for every property.
    # Exclude the overlap explicitly so a legacy row whose id equals ref_id
    # is decoded once, exactly as it was with the OR predicate.
    matching_cache = (
        select(EntityTimeSeriesCache)
        .where(col(EntityTimeSeriesCache.ref_id) == wanted_rows.c.ref_id)
        .union_all(
            select(EntityTimeSeriesCache).where(
                col(EntityTimeSeriesCache.id) == wanted_rows.c.ref_id,
                col(EntityTimeSeriesCache.ref_id).is_distinct_from(wanted_rows.c.ref_id),
            )
        )
        .offset(0)
        .lateral("matching_cache")
    )
    cache = aliased(EntityTimeSeriesCache, matching_cache)
    rows = session.execute(
        select(
            col(cache.id),
            col(cache.ref_id),
            col(cache.entity_id),
            col(cache.mapping_id),
            col(cache.property_name),
            col(cache.value_type),
            col(cache.observed_at),
            col(cache.value_number),
            col(cache.value_string),
            col(cache.value_boolean),
            col(cache.value_datetime),
            col(cache.updated_at),
        )
        .select_from(wanted_rows.join(matching_cache, true()))
        .outerjoin(legacy, col(cache.ref_id) == col(legacy.id))
        .outerjoin(source, col(cache.source_ref_id) == col(source.id))
        .join(
            DataTable,
            col(DataTable.id) == func.coalesce(col(legacy.datatable_id), col(source.datatable_id)),
        )
        .where(
            col(DataTable.archived_at).is_(None),
            col(DataTable.live_transaction_id).is_not(None),
            col(cache.source_transaction_id) == col(DataTable.live_transaction_id),
            col(cache.tenant_id).is_not_distinct_from(col(DataTable.tenant_id)),
            or_(
                and_(
                    col(cache.updated_at) >= col(legacy.updated_at),
                    col(cache.entity_id) == col(legacy.entity_id),
                    col(cache.mapping_id) == col(legacy.mapping_id),
                    col(cache.property_name) == col(legacy.property_name),
                    col(cache.value_type) == col(legacy.value_type),
                    col(legacy.project_id) == col(DataTable.project_id),
                    col(legacy.tenant_id).is_not_distinct_from(col(DataTable.tenant_id)),
                ),
                and_(
                    cache_freshness_clause(cache, source),
                    col(cache.entity_id) == col(source.entity_id),
                    col(cache.mapping_id) == col(source.mapping_id),
                    col(source.project_id) == col(DataTable.project_id),
                    col(source.tenant_id).is_not_distinct_from(col(DataTable.tenant_id)),
                ),
            ),
        )
    )
    requested = {ref.id: ref for ref in refs}
    series: dict[uuid.UUID, CachedSeries] = {}
    equivalents: dict[tuple[Any, ...], tuple[datetime, CachedSeries]] = {}
    for row in rows:
        key = row.ref_id if row.ref_id is not None else row.id
        ref = requested.get(key)
        if ref is None or (row.entity_id, row.mapping_id, row.property_name, row.value_type) != (
            ref.entity_id,
            ref.mapping_id,
            ref.property_name,
            ref.value_type,
        ):
            continue
        candidate = _series_from_cache_row(row, ref_id=key)
        if candidate is None:
            continue
        series[key] = candidate
        source_key = cache_source_key(ref)
        cached_at = _naive_utc(row.updated_at)
        previous = equivalents.get(source_key)
        if previous is None or cached_at > previous[0]:
            equivalents[source_key] = (cached_at, series[key])
    missing = [
        ref
        for ref in refs
        if ref.id not in series
        and (
            (equivalent := equivalents.get(cache_source_key(ref))) is None
            or equivalent[0] < _naive_utc(ref.updated_at)
        )
    ]
    if missing:
        cache = EntityTimeSeriesCache
        definition = EntityTimeSeriesPropertyDefinition
        donor_predicates = []
        seen_source_keys: set[tuple[Any, ...]] = set()
        for ref in missing:
            source_key = cache_source_key(ref)
            if source_key in seen_source_keys:
                continue
            seen_source_keys.add(source_key)
            donor_predicates.append(
                and_(
                    col(source.tenant_id).is_not_distinct_from(ref.tenant_id),
                    col(source.project_id) == ref.project_id,
                    owned_by_label_clause(source, ref.project_branch_id),
                    col(source.datatable_id) == ref.datatable_id,
                    col(source.identity_filter) == ref.identity_filter,
                    col(definition.property_name) == ref.property_name,
                    col(definition.timestamp_column) == ref.timestamp_column,
                    col(definition.value_column) == ref.value_column,
                    col(definition.value_type) == ref.value_type,
                )
            )
        donor_rows = session.execute(
            select(cache, source, definition)
            .join(source, col(cache.source_ref_id) == col(source.id))
            .join(
                definition,
                and_(
                    col(definition.mapping_id) == col(source.mapping_id),
                    same_owner_clause(definition, source),
                    col(definition.definition_fingerprint) == col(source.definition_fingerprint),
                    col(definition.property_name) == col(cache.property_name),
                ),
            )
            .join(DataTable, col(DataTable.id) == col(source.datatable_id))
            .where(
                or_(*donor_predicates),
                col(DataTable.archived_at).is_(None),
                col(DataTable.live_transaction_id).is_not(None),
                col(cache.source_transaction_id) == col(DataTable.live_transaction_id),
                col(cache.tenant_id).is_not_distinct_from(col(DataTable.tenant_id)),
                cache_freshness_clause(cache, source),
                col(cache.entity_id) == col(source.entity_id),
                col(cache.mapping_id) == col(source.mapping_id),
                col(source.project_id) == col(DataTable.project_id),
                col(source.tenant_id).is_not_distinct_from(col(DataTable.tenant_id)),
            )
        ).all()
        for row, donor_source, donor_definition in donor_rows:
            donor_key = cache_source_key_parts(
                tenant_id=donor_source.tenant_id,
                project_id=donor_source.project_id,
                project_branch_id=donor_source.project_branch_id,
                datatable_id=donor_source.datatable_id,
                property_name=donor_definition.property_name,
                timestamp_column=donor_definition.timestamp_column,
                value_column=donor_definition.value_column,
                value_type=donor_definition.value_type,
                identity_filter=donor_source.identity_filter,
            )
            candidate = _series_from_cache_row(row, ref_id=row.id)
            if candidate is None:
                continue
            cached_at = _naive_utc(row.updated_at)
            previous = equivalents.get(donor_key)
            if previous is None or cached_at > previous[0]:
                equivalents[donor_key] = (cached_at, candidate)
    for ref in refs:
        if ref.id in series:
            continue
        equivalent = equivalents.get(cache_source_key(ref))
        if equivalent is not None and equivalent[0] >= _naive_utc(ref.updated_at):
            # Versioned mappings may publish identical source queries. Keep
            # each reference's provenance without rescanning an already fresh
            # series from the same entity, scope, columns and identity filter.
            series[ref.id] = replace(equivalent[1], ref_id=ref.id)
    return series


def _series_from_cache_row(
    row: EntityTimeSeriesCache | Row[Any],
    *,
    ref_id: uuid.UUID,
) -> CachedSeries | None:
    column = _VALUE_COLUMN.get(row.value_type)
    if column is None:
        return None
    values = getattr(row, column)
    if values is None or len(values) != len(row.observed_at):
        return None
    dated = [(stamp, value) for stamp, value in zip(row.observed_at, values) if stamp is not None]
    stamps = [stamp for stamp, _value in dated]
    if any(left > right for left, right in zip(stamps, stamps[1:])):
        return None
    return CachedSeries(
        ref_id=ref_id,
        entity_id=row.entity_id,
        property_name=row.property_name,
        value_type=row.value_type,
        observed_at=stamps,
        values=[value for _stamp, value in dated],
    )


def cache_source_key(ref: EntityTimeSeriesPropertyRef) -> tuple[Any, ...]:
    # Entity and mapping ids describe who declared the pointer, not what the
    # pointer reads. Canonical merges and mapping revisions can leave several
    # refs for the exact same source slice; reusing a fresh packed series is
    # safe only when the authorization scope, table, columns, type, and bound
    # identity values below are identical.
    return cache_source_key_parts(
        tenant_id=ref.tenant_id,
        project_id=ref.project_id,
        project_branch_id=ref.project_branch_id,
        datatable_id=ref.datatable_id,
        property_name=ref.property_name,
        timestamp_column=ref.timestamp_column,
        value_column=ref.value_column,
        value_type=ref.value_type,
        identity_filter=ref.identity_filter,
    )


def cache_source_key_parts(
    *,
    tenant_id: uuid.UUID | None,
    project_id: uuid.UUID,
    project_branch_id: uuid.UUID | None,
    datatable_id: uuid.UUID,
    property_name: str,
    timestamp_column: str,
    value_column: str,
    value_type: str,
    identity_filter: dict[str, Any],
) -> tuple[Any, ...]:
    return (
        tenant_id,
        project_id,
        project_branch_id,
        datatable_id,
        property_name,
        timestamp_column,
        value_column,
        value_type,
        json.dumps(identity_filter, sort_keys=True, separators=(",", ":")),
    )


__all__ = [
    "CachedSeries",
    "cache_source_key",
    "cache_source_key_parts",
    "load_cached_series",
]


def cached_points(
    session: Session,
    *,
    refs: list[Any],
    start: datetime,
    end: datetime,
    granularity: str,
    limit: int,
) -> list[dict[str, Any]] | None:
    """Return the same bounded scalar slice, or a miss for the source reader."""
    from backend.modules.ontology.timeseries.service import (
        Granularity,
        _bucket_direct_points,
        _coerce_value,
    )

    cached = load_cached_series(session, refs=refs)
    if any(ref.id not in cached for ref in refs):
        return None
    points: list[tuple[datetime, int, dict[str, Any]]] = []
    for index, ref in enumerate(refs):
        series = cached[ref.id]
        left = bisect_left(series.observed_at, _naive_utc(start))
        right = bisect_right(series.observed_at, _naive_utc(end))
        if granularity == "raw":
            right = min(right, left + limit + 1)
        selected = [
            {
                "timestamp": series.observed_at[pos],
                "value": _coerce_value(series.values[pos], ref.value_type),
            }
            for pos in range(left, right)
        ]
        if granularity != "raw":
            selected = _bucket_direct_points(
                selected,
                granularity=cast(Granularity, granularity),
                value_type=ref.value_type,
            )
        points.extend(
            (point["timestamp"], index, {**point, "source_ref_id": str(ref.id)})
            for point in selected[: limit + 1]
        )
    points.sort(key=lambda item: (item[0], item[1]))
    return [point for _stamp, _index, point in points[: limit + 1]]
