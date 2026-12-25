"""Read a bounded window from packed time-series cache arrays in Postgres."""

from __future__ import annotations

import uuid
from bisect import bisect_left, bisect_right
from dataclasses import replace
from datetime import datetime, timezone
from typing import Any

from sqlalchemy import DateTime, Text, bindparam, text
from sqlalchemy.dialects.postgresql import ARRAY, UUID
from sqlmodel import Session

from backend.core.db.row_security_joins import row_security_join
from backend.core.ontology.branch_visibility import same_scope_sql
from backend.models.tables.tabular_ontology import EntityTimeSeriesPropertyRef
from backend.modules.ontology.timeseries.cache_freshness import cache_freshness_sql
from backend.modules.ontology.timeseries.cache_read import (
    CachedSeries,
    cache_source_key,
    cache_source_key_parts,
    load_cached_series,
)

_DATATABLE_JOIN = row_security_join(
    "data_tables", "datatable", "legacy.datatable_id, source.datatable_id"
)


def load_cached_series_window(
    session: Session,
    *,
    refs: list[EntityTimeSeriesPropertyRef],
    start: datetime,
    end: datetime,
) -> dict[uuid.UUID, CachedSeries]:
    """Return fresh cache hits bounded in SQL, with one preceding observation.

    The predecessor makes a snapshot anywhere inside the window exact. Complete
    first/last bounds remain available without transferring complete arrays.
    Invalid or missing packed rows use the existing full-cache path and are
    sliced locally, preserving the cache-as-accelerator fallback contract.
    """
    if not refs:
        return {}
    requested = {ref.id: ref for ref in refs}
    rows = session.execute(
        _WINDOW_QUERY,
        {
            "entity_ids": list(dict.fromkeys(ref.entity_id for ref in refs)),
            "property_names": list(dict.fromkeys(ref.property_name for ref in refs)),
            "start": _naive_utc(start),
            "end": _naive_utc(end),
        },
    )
    series: dict[uuid.UUID, CachedSeries] = {}
    equivalents: dict[tuple[Any, ...], tuple[datetime, CachedSeries]] = {}
    for row in rows:
        key = row.ref_id if row.ref_id is not None else row.id
        candidate = _series_from_row(row, ref_id=key)
        if candidate is None:
            continue
        ref = requested.get(key)
        if ref is not None and (
            row.entity_id,
            row.mapping_id,
            row.property_name,
            row.value_type,
        ) == (ref.entity_id, ref.mapping_id, ref.property_name, ref.value_type):
            series[key] = candidate
        if row.source_project_id is not None and row.source_timestamp_column is not None:
            source_key = cache_source_key_parts(
                tenant_id=row.source_tenant_id,
                project_id=row.source_project_id,
                project_branch_id=row.source_project_branch_id,
                datatable_id=row.source_datatable_id,
                property_name=row.property_name,
                timestamp_column=row.source_timestamp_column,
                value_column=row.source_value_column,
                value_type=row.value_type,
                identity_filter=row.source_identity_filter or {},
            )
            cached_at = _naive_utc(row.cached_at)
            previous = equivalents.get(source_key)
            if previous is None or cached_at > previous[0]:
                equivalents[source_key] = (cached_at, candidate)
    for ref in refs:
        if ref.id in series:
            continue
        equivalent = equivalents.get(cache_source_key(ref))
        if equivalent is not None and equivalent[0] >= _naive_utc(ref.updated_at):
            series[ref.id] = replace(equivalent[1], ref_id=ref.id)

    misses = [ref for ref in refs if ref.id not in series]
    if misses:
        for ref_id, complete in load_cached_series(session, refs=misses).items():
            series[ref_id] = _slice_complete_series(complete, start=start, end=end)
    return series


def _series_from_row(row: Any, *, ref_id: uuid.UUID) -> CachedSeries | None:
    values = {
        "number": row.value_number,
        "string": row.value_string,
        "boolean": row.value_boolean,
        "datetime": row.value_datetime,
    }.get(row.value_type)
    stamps = list(row.observed_at or [])
    if values is None or len(values) != len(stamps):
        return None
    return CachedSeries(
        ref_id=ref_id,
        entity_id=row.entity_id,
        property_name=row.property_name,
        value_type=row.value_type,
        observed_at=stamps,
        values=list(values),
        complete_first_observed_at=row.first_observed_at,
        complete_last_observed_at=row.last_observed_at,
    )


def _slice_complete_series(series: CachedSeries, *, start: datetime, end: datetime) -> CachedSeries:
    start_naive, end_naive = _naive_utc(start), _naive_utc(end)
    left = bisect_left(series.observed_at, start_naive)
    if left:
        left -= 1
    right = bisect_right(series.observed_at, end_naive)
    return replace(
        series,
        observed_at=series.observed_at[left:right],
        values=series.values[left:right],
        complete_first_observed_at=series.first_observed_at,
        complete_last_observed_at=series.last_observed_at,
    )


def _naive_utc(value: datetime) -> datetime:
    if value.tzinfo is None:
        return value
    return value.astimezone(timezone.utc).replace(tzinfo=None)


_WINDOW_QUERY = text(
    f"""
    SELECT cache.id, cache.ref_id, cache.entity_id, cache.mapping_id,
           cache.property_name, cache.value_type, cache.updated_at AS cached_at,
           source.tenant_id AS source_tenant_id,
           source.project_id AS source_project_id,
           source.project_branch_id AS source_project_branch_id,
           source.datatable_id AS source_datatable_id,
           source.identity_filter AS source_identity_filter,
           definition.timestamp_column AS source_timestamp_column,
           definition.value_column AS source_value_column,
           bounds.first_observed_at, bounds.last_observed_at,
           COALESCE(cache.observed_at[bounds.lower_position:bounds.upper_position],
                    '{{}}'::timestamp[]) AS observed_at,
           COALESCE(cache.value_number[bounds.lower_position:bounds.upper_position],
                    '{{}}'::double precision[]) AS value_number,
           COALESCE(cache.value_string[bounds.lower_position:bounds.upper_position],
                    '{{}}'::text[]) AS value_string,
           COALESCE(cache.value_boolean[bounds.lower_position:bounds.upper_position],
                    '{{}}'::boolean[]) AS value_boolean,
           COALESCE(cache.value_datetime[bounds.lower_position:bounds.upper_position],
                    '{{}}'::timestamp[]) AS value_datetime
      FROM entity_timeseries_cache cache
      LEFT JOIN entity_timeseries_property_refs legacy ON cache.ref_id = legacy.id
      LEFT JOIN entity_timeseries_source_refs source ON cache.source_ref_id = source.id
      LEFT JOIN entity_timeseries_property_definitions definition
        ON definition.mapping_id = source.mapping_id
       AND {
        same_scope_sql(
            "definition.project_branch_id",
            "source.project_branch_id",
            left_table="entity_timeseries_property_definitions",
            right_table="entity_timeseries_source_refs",
        )
    }
       AND definition.definition_fingerprint = source.definition_fingerprint
       AND definition.property_name = cache.property_name
      {_DATATABLE_JOIN}
      LEFT JOIN LATERAL (
        SELECT min(dated.stamp) AS first_observed_at,
               max(dated.stamp) AS last_observed_at,
               LEAST(
                 min(dated.position) FILTER (WHERE dated.stamp >= :start
                                               AND dated.stamp <= :end),
                 max(dated.position) FILTER (WHERE dated.stamp < :start)
               ) AS lower_position,
               COALESCE(
                 max(dated.position) FILTER (WHERE dated.stamp >= :start
                                               AND dated.stamp <= :end),
                 max(dated.position) FILTER (WHERE dated.stamp < :start)
               ) AS upper_position,
               bool_and(dated.previous_stamp IS NULL OR dated.previous_stamp <= dated.stamp)
                 AS is_sorted
          FROM (
            SELECT observations.stamp, observations.position,
                   lag(observations.stamp) OVER (ORDER BY observations.position)
                     AS previous_stamp
              FROM unnest(cache.observed_at) WITH ORDINALITY
                AS observations(stamp, position)
             WHERE observations.stamp IS NOT NULL
          ) dated
      ) bounds ON TRUE
     WHERE cache.entity_id = ANY(CAST(:entity_ids AS uuid[]))
       AND cache.property_name = ANY(CAST(:property_names AS text[]))
       AND datatable.archived_at IS NULL
       AND datatable.live_transaction_id IS NOT NULL
       AND cache.source_transaction_id = datatable.live_transaction_id
       AND cache.tenant_id IS NOT DISTINCT FROM datatable.tenant_id
       AND bounds.is_sorted IS NOT FALSE
       AND CASE cache.value_type
             WHEN 'number' THEN cardinality(cache.value_number)
             WHEN 'string' THEN cardinality(cache.value_string)
             WHEN 'boolean' THEN cardinality(cache.value_boolean)
             WHEN 'datetime' THEN cardinality(cache.value_datetime)
           END = cardinality(cache.observed_at)
       AND (
         (cache.updated_at >= legacy.updated_at
          AND cache.entity_id = legacy.entity_id
          AND cache.mapping_id = legacy.mapping_id
          AND cache.property_name = legacy.property_name
          AND cache.value_type = legacy.value_type
          AND legacy.project_id = datatable.project_id
          AND legacy.tenant_id IS NOT DISTINCT FROM datatable.tenant_id)
         OR
         ({cache_freshness_sql("cache", "source")}
          AND cache.entity_id = source.entity_id
          AND cache.mapping_id = source.mapping_id
          AND source.project_id = datatable.project_id
          AND source.tenant_id IS NOT DISTINCT FROM datatable.tenant_id)
       )
    """
).bindparams(
    bindparam("entity_ids", type_=ARRAY(UUID(as_uuid=True))),
    bindparam("property_names", type_=ARRAY(Text())),
    bindparam("start", type_=DateTime(timezone=False)),
    bindparam("end", type_=DateTime(timezone=False)),
)


__all__ = ["load_cached_series_window"]
